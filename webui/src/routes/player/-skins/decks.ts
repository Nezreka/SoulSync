/**
 * the sums behind the stages, the same as the app's (skins/Decks.kt,
 * SnowField.kt), so a needle is over the same groove on a phone and here.
 */

/**
 * a record and its arm. everything is in record radii: the record is a circle
 * of 1 around 0,0, y grows downwards. the needle really is over the place that
 * plays, so where you put it down is where it goes on.
 */
export const vinyl = {
  /** the first groove, and the last one before the label */
  OUTER: 0.94,
  INNER: 0.42,
  PIVOT_X: 1.12,
  PIVOT_Y: -0.92,
  /** pivot to needle: a little past the middle of the record, as on a real arm */
  ARM: 1.52,
  /** a turn of a real record, 33 and a third a minute */
  TURNS_PER_SECOND: 33.333 / 60,

  radius(progress: number): number {
    return this.OUTER + (this.INNER - this.OUTER) * clamp(progress);
  },
  progress(radius: number): number {
    return clamp((radius - this.OUTER) / (this.INNER - this.OUTER));
  },
  /** the arm's direction, in radians, that puts the needle ``radius`` from the middle */
  angleAt(radius: number): number {
    const far = Math.hypot(this.PIVOT_X, this.PIVOT_Y);
    const toMiddle = Math.atan2(-this.PIVOT_Y, -this.PIVOT_X);
    const cos = (this.ARM * this.ARM + far * far - radius * radius) / (2 * this.ARM * far);
    // of the two ways to reach it, the one that comes from the right
    return toMiddle - Math.acos(Math.min(1, Math.max(-1, cos)));
  },
  angle(progress: number): number {
    return this.angleAt(this.radius(progress));
  },
  /** the arm in its rest, beside the record */
  rest(): number {
    return this.angleAt(1.1);
  },
  needle(angle: number): [number, number] {
    return [this.PIVOT_X + this.ARM * Math.cos(angle), this.PIVOT_Y + this.ARM * Math.sin(angle)];
  },
  /** a pointer at x, y holding the arm: where the needle would be. null: off the record */
  at(x: number, y: number): number | null {
    const [nx, ny] = this.needle(Math.atan2(y - this.PIVOT_Y, x - this.PIVOT_X));
    const r = Math.hypot(nx, ny);
    // under the label's edge there are no grooves, it stays on the last one
    return r > this.OUTER + 0.07 ? null : this.progress(r);
  },
};

export function clamp(v: number, low = 0, high = 1): number {
  return Math.min(high, Math.max(low, v));
}

/** the two reels of a tape. what leaves one lands on the other, so the pictures agree with the time */
export const reels = {
  /** how far the wound tape reaches, where the bare hub is ``hub`` and a full reel ``full`` */
  radius(share: number, hub: number, full: number): number {
    return Math.sqrt(hub * hub + (full * full - hub * hub) * clamp(share));
  },
  /** radians a second for a reel of ``radius``: the tape runs evenly, so the small one turns faster */
  speed(radius: number, tape: number): number {
    return radius <= 0 ? 0 : tape / radius;
  },
};

const PULL = 17;
const EASE = 0.81;

/**
 * a needle that moves like a real vu meter's: a third of a second to get
 * there, a hair too far, back. 0 to 1 is the whole scale.
 */
export class VuNeedle {
  at = 0;
  private speed = 0;

  step(target: number, seconds: number) {
    // small steps, so a slow frame doesn't throw it off the scale
    let left = clamp(seconds, 0, 0.25);
    while (left > 0) {
      const dt = Math.min(left, 0.004);
      this.speed += (PULL * PULL * (target - this.at) - 2 * EASE * PULL * this.speed) * dt;
      this.at = clamp(this.at + this.speed * dt, 0, 1.04);
      left -= dt;
    }
  }
}

export const vu = {
  /** the level that reads 0 on the scale. songs are mastered far louder than radio was */
  ZERO_DB: -13,
  /** 0 sits at 71 % of the scale and +3 at its end, as printed on the real thing */
  ZERO_AT: 0.708,
  MARKS: [-20, -10, -7, -5, -3, 0, 3],
  /** where a level (0 to 1, rms) puts the needle */
  place(rms: number): number {
    return rms <= 0 ? 0 : clamp((this.ZERO_AT * rms) / 10 ** (this.ZERO_DB / 20));
  },
  mark(db: number): number {
    return this.ZERO_AT * 10 ** (db / 20);
  },
};

/** a ring around the cover that is the song: 0 at the top, clockwise */
export const ring = {
  angle(progress: number): number {
    return -Math.PI / 2 + 2 * Math.PI * clamp(progress);
  },
  progress(x: number, y: number): number {
    const a = (Math.atan2(y, x) + Math.PI / 2) / (2 * Math.PI);
    return a < 0 ? a + 1 : a;
  },
  /** dragging past the top doesn't jump from the end to the start */
  drag(from: number, to: number): number {
    return to - from > 0.5 ? 0 : from - to > 0.5 ? 1 : to;
  },
};

/** the way from one point around the middle to another, in radians, the short way */
export function turned(fromX: number, fromY: number, toX: number, toY: number): number {
  const d = Math.atan2(toY, toX) - Math.atan2(fromY, fromX);
  return d > Math.PI ? d - 2 * Math.PI : d < -Math.PI ? d + 2 * Math.PI : d;
}

/** the snow in a globe: a circle of 1 around 0,0, y down. a stir throws it up again */
export class SnowField {
  readonly x: Float32Array;
  readonly y: Float32Array;
  readonly size: Float32Array;
  private readonly vx: Float32Array;
  private readonly vy: Float32Array;

  constructor(readonly count = 110) {
    this.x = new Float32Array(count);
    this.y = new Float32Array(count);
    this.size = Float32Array.from({ length: count }, () => 0.5 + Math.random());
    this.vx = new Float32Array(count);
    this.vy = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      do {
        this.x[i] = Math.random() * 2 - 1;
        this.y[i] = Math.random() * 2 - 1;
      } while (Math.hypot(this.x[i], this.y[i]) > 0.97);
    }
  }

  /** ``beat`` lifts it a little with the music */
  step(dt: number, beat = 0) {
    const t = clamp(dt, 0, 0.05);
    const drag = 1 - Math.min(1, 1.6 * t);
    for (let i = 0; i < this.count; i++) {
      // light flakes hang longer than heavy ones, and none falls straight
      const pull = 0.1 + 0.1 * this.size[i];
      this.vx[i] = (this.vx[i] + (Math.random() - 0.5) * 0.9 * t) * drag;
      this.vy[i] =
        (this.vy[i] + (pull + (Math.random() - 0.5) * 0.9 - beat * 0.35 * Math.random()) * t) *
        drag;
      this.x[i] += this.vx[i] * t;
      this.y[i] += this.vy[i] * t;
      const r = Math.hypot(this.x[i], this.y[i]);
      if (r <= 0.97) continue;
      // along the glass, not through it
      this.x[i] *= 0.97 / r;
      this.y[i] *= 0.97 / r;
      const out = (this.vx[i] * this.x[i] + this.vy[i] * this.y[i]) / (0.97 * 0.97);
      if (out > 0) {
        this.vx[i] -= out * this.x[i];
        this.vy[i] -= out * this.y[i];
      }
    }
  }

  stir(kx: number, ky: number) {
    const k = Math.hypot(kx, ky);
    for (let i = 0; i < this.count; i++) {
      this.vx[i] += kx * (0.4 + Math.random()) + (Math.random() - 0.5) * 0.5 * k;
      this.vy[i] += ky * (0.4 + Math.random()) + (Math.random() - 0.5) * 0.5 * k;
    }
  }
}
