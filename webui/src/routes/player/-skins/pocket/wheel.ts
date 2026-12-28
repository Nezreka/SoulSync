/**
 * a wheel under a thumb: round and round for up and down, and five keys on it.
 * places are from its middle, x to the right and y down. the same sums as the
 * app's Wheel.kt.
 */

export type WheelKey = 'menu' | 'next' | 'play' | 'previous' | 'pick';

/** how much of it the key in the middle takes */
export const INNER = 0.38;
/** once around is this many steps */
export const ROUND = 24;
const STEP = (2 * Math.PI) / ROUND;

export class Wheel {
  /** what's under the finger, until it turns out to be a turn. null: nothing */
  key: WheelKey | null = null;
  private last = 0;
  private left = 0;
  private way = 0;
  private turning = false;
  private times: number[] = [];

  /** it's on its way round, even if it's no step yet: that thumb isn't holding a key */
  get rolls() {
    return Math.abs(this.way) > STEP * 0.65;
  }

  /** ``size``: how far the edge is from the middle. false: beside the wheel */
  down(x: number, y: number, size: number): boolean {
    const far = Math.hypot(x, y) / size;
    this.turning = false;
    this.left = 0;
    this.way = 0;
    this.times = [];
    // thumbs are wide: a little over the edge still counts
    this.key = far > 1.12 ? null : far < INNER ? 'pick' : side(x, y);
    this.last = Math.atan2(y, x);
    return this.key !== null;
  }

  /** how many steps it went on, clockwise is more */
  move(x: number, y: number, at: number): number {
    if (this.key === 'pick' || (this.key === null && !this.turning)) return 0;
    const now = Math.atan2(y, x);
    let by = now - this.last;
    if (by > Math.PI) by -= 2 * Math.PI;
    if (by < -Math.PI) by += 2 * Math.PI;
    this.last = now;
    // straight across the middle isn't a turn
    if (Math.abs(by) > Math.PI * 0.6) return 0;
    this.left += by;
    this.way += by;
    // the first step takes a whole one: a thumb that presses rolls a little
    const n = Math.trunc(this.left / STEP);
    if (!n) return 0;
    this.left -= n * STEP;
    this.turning = true;
    this.key = null;
    for (let i = 0; i < Math.abs(n); i++) this.times.push(at);
    while (this.times.length && at - this.times[0] > 400) this.times.shift();
    return n;
  }

  /** let go: the key that was pressed, if it was one */
  up(): WheelKey | null {
    const { key } = this;
    this.key = null;
    this.turning = false;
    return key;
  }

  /** a held key did its thing already */
  spent() {
    this.key = null;
  }

  /** rows a step is worth in a list of ``rows``: fast fingers get through a long one */
  gear = (rows: number): number => {
    const perSecond = this.times.length * 2.5;
    return capped(perSecond < 15 ? 1 : perSecond < 25 ? 2 : perSecond < 38 ? 4 : 8, rows);
  };
}

const side = (x: number, y: number): WheelKey =>
  Math.abs(x) > Math.abs(y) ? (x > 0 ? 'next' : 'previous') : y > 0 ? 'play' : 'menu';

/** a short list has only one gear */
const capped = (gear: number, rows: number) => Math.min(gear, Math.max(1, Math.trunc(rows / 25)));

/** an arrow key that's held gets faster too */
export const gearOf = (times: number, rows: number) =>
  capped(times < 10 ? 1 : times < 25 ? 2 : times < 50 ? 4 : 8, rows);
