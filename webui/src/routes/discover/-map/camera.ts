/** where we're looking from, and how to get there. no canvas in here */

export interface Camera {
  x: number;
  y: number;
  /** pixels for one step of the map */
  k: number;
}

export interface Room {
  width: number;
  height: number;
  /** covered by the bars and the panel, so the middle is the middle of what's seen */
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface Round {
  x: number;
  y: number;
  r: number;
}

export const middle = (room: Room) => ({
  x: (room.left + room.width - room.right) / 2,
  y: (room.top + room.height - room.bottom) / 2,
});

export function toScreen(cam: Camera, room: Room, x: number, y: number) {
  const m = middle(room);
  return { x: (x - cam.x) * cam.k + m.x, y: (y - cam.y) * cam.k + m.y };
}

export function toWorld(cam: Camera, room: Room, x: number, y: number) {
  const m = middle(room);
  return { x: (x - m.x) / cam.k + cam.x, y: (y - m.y) / cam.k + cam.y };
}

/** closer or further, with whatever is under the pointer staying there */
export function zoomAt(
  cam: Camera,
  room: Room,
  at: { x: number; y: number },
  by: number,
  [least, most]: [number, number],
): Camera {
  const k = Math.min(most, Math.max(least, cam.k * by));
  const under = toWorld(cam, room, at.x, at.y);
  const m = middle(room);
  return { k, x: under.x - (at.x - m.x) / k, y: under.y - (at.y - m.y) / k };
}

/** everything in `rounds` seen at once */
export function fit(rounds: Round[], room: Room, most = Infinity): Camera {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const { x, y, r } of rounds) {
    x0 = Math.min(x0, x - r);
    y0 = Math.min(y0, y - r);
    x1 = Math.max(x1, x + r);
    y1 = Math.max(y1, y + r);
  }
  if (x0 > x1) return { x: 0, y: 0, k: 1 };
  const wide = Math.max(80, room.width - room.left - room.right - 24);
  const high = Math.max(80, room.height - room.top - room.bottom - 24);
  const k = Math.min(wide / Math.max(x1 - x0, 1e-3), high / Math.max(y1 - y0, 1e-3), most);
  return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, k };
}

const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

/**
 * part of the way from one place to another. the zoom goes by steps of equal
 * feel, and the place follows the zoom, so a flight in goes to its target
 * instead of past it
 */
export function between(from: Camera, to: Camera, t: number): Camera {
  if (t >= 1) return to;
  const s = ease(Math.max(0, t));
  const k = from.k * (to.k / from.k) ** s;
  const grown = Math.abs(to.k - from.k) < 1e-6 ? s : (1 / from.k - 1 / k) / (1 / from.k - 1 / to.k);
  return { k, x: from.x + (to.x - from.x) * grown, y: from.y + (to.y - from.y) * grown };
}

/** who's under the pointer, without asking all of them */
export class Grid {
  private readonly cells = new Map<number, number[]>();
  private readonly widest: number;

  constructor(
    private readonly xs: ArrayLike<number>,
    private readonly ys: ArrayLike<number>,
    private readonly rs: ArrayLike<number>,
    private readonly cell = 4,
  ) {
    let widest = 0;
    for (let i = 0; i < xs.length; i++) {
      widest = Math.max(widest, rs[i]);
      const key = this.key(Math.floor(xs[i] / cell), Math.floor(ys[i] / cell));
      const had = this.cells.get(key);
      if (had) had.push(i);
      else this.cells.set(key, [i]);
    }
    this.widest = widest;
  }

  private key(cx: number, cy: number) {
    return (cx + 32768) * 65536 + (cy + 32768);
  }

  /** the closest dot at this place, `slack` being how far beside it still counts */
  at(x: number, y: number, slack: number, counts: (i: number) => boolean = () => true): number {
    const reach = this.widest + slack;
    let best = -1;
    let least = Infinity;
    for (let cx = Math.floor((x - reach) / this.cell); cx * this.cell <= x + reach; cx++) {
      for (let cy = Math.floor((y - reach) / this.cell); cy * this.cell <= y + reach; cy++) {
        for (const i of this.cells.get(this.key(cx, cy)) ?? []) {
          const off = Math.hypot(this.xs[i] - x, this.ys[i] - y) - this.rs[i];
          if (off <= slack && off < least && counts(i)) {
            least = off;
            best = i;
          }
        }
      }
    }
    return best;
  }
}

/** keeps names from lying on each other: whoever asks first gets the room */
export class NameRoom {
  private readonly taken = new Map<number, [number, number, number, number][]>();

  take(x0: number, y0: number, x1: number, y1: number): boolean {
    const cells: number[] = [];
    for (let cx = Math.floor(x0 / 120); cx <= Math.floor(x1 / 120); cx++) {
      for (let cy = Math.floor(y0 / 60); cy <= Math.floor(y1 / 60); cy++) {
        const key = (cx + 512) * 4096 + cy + 512;
        for (const [a, b, c, d] of this.taken.get(key) ?? []) {
          if (x0 < c && x1 > a && y0 < d && y1 > b) return false;
        }
        cells.push(key);
      }
    }
    for (const key of cells) {
      const had = this.taken.get(key);
      if (had) had.push([x0, y0, x1, y1]);
      else this.taken.set(key, [[x0, y0, x1, y1]]);
    }
    return true;
  }
}
