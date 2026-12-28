/**
 * a walk through a brick maze that never ends, with the covers of your queue
 * on its walls. it walks faster with the bass, and the light jumps on a beat.
 */

import type { OldSound } from './sound';

import { dim } from './colours';
import { dice, type OldPicture, OldScreen } from './screen';

const SIDE = 21;
const TEX = 32;
const CALM = 0.88;
const WIDE = 0.72;
const QUARTER = Math.PI / 2;
const DX = [1, 0, -1, 0];
const DY = [0, 1, 0, -1];

function texture(by: (x: number, y: number, r: ReturnType<typeof dice>) => number) {
  const r = dice(3);
  return Uint32Array.from({ length: TEX * TEX }, (_, i) => by(i % TEX, Math.floor(i / TEX), r));
}

function near(c: number, r: ReturnType<typeof dice>, by: number) {
  const n = r.int(-by, by + 1);
  const one = (s: number) => Math.min(255, Math.max(0, ((c >> s) & 255) + n)) << s;
  return one(16) | one(8) | one(0);
}

const BRICK = texture((x, y, r) => {
  const row = y >> 3;
  const over = x + (row % 2 ? 8 : 0);
  if (y % 8 === 0 || over % 16 === 0) return near(0xb8b0a4, r, 8);
  return near((row * 5 + ((over >> 4) % 2) * 3) % 4 === 0 ? 0x9c2a1c : 0xb43824, r, 12);
});
const WOOD = texture((x, y, r) => {
  if (x % 8 === 0) return 0x3e2410;
  if ((y + (x >> 3) * 13) % TEX === 0) return 0x4a2c14;
  return near((x >> 3) % 2 ? 0x7a4c22 : 0x8a5a2c, r, 9);
});
const CEILING = texture((x, y, r) =>
  x % 16 === 0 || y % 16 === 0 ? 0x8e9298 : near(0xc4c8cc, r, 16),
);

export class Maze extends OldScreen {
  private readonly r: ReturnType<typeof dice>;
  /** true: a wall. odd places are the paths' */
  readonly walls: boolean[][];
  private cx = 1;
  private cy = 1;
  private dir: number;
  private angle: number;
  private turnTo: number;
  private gone = 0;
  private lit = CALM;

  constructor(
    w: number,
    h: number,
    private readonly seed = 11,
  ) {
    super(w, h);
    this.r = dice(seed);
    this.walls = this.dig();
    this.dir = [0, 1, 2, 3].find((d) => this.free(1 + DX[d], 1 + DY[d])) ?? 0;
    this.angle = this.dir * QUARTER;
    this.turnTo = this.angle;
  }

  get x() {
    return this.cx + 0.5 + DX[this.dir] * this.gone;
  }

  get y() {
    return this.cy + 0.5 + DY[this.dir] * this.gone;
  }

  private free(x: number, y: number) {
    return this.walls[y]?.[x] === false;
  }

  private dig() {
    const m = Array.from({ length: SIDE }, () => Array.from({ length: SIDE }, () => true));
    const way: [number, number][] = [[1, 1]];
    m[1][1] = false;
    while (way.length) {
      const [x, y] = way[way.length - 1];
      const next = [0, 1, 2, 3].filter((d) => {
        const nx = x + 2 * DX[d];
        const ny = y + 2 * DY[d];
        return nx > 0 && ny > 0 && nx < SIDE - 1 && ny < SIDE - 1 && m[ny][nx];
      });
      if (!next.length) {
        way.pop();
        continue;
      }
      const d = next[this.r.int(0, next.length)];
      m[y + DY[d]][x + DX[d]] = false;
      m[y + 2 * DY[d]][x + 2 * DX[d]] = false;
      way.push([x + 2 * DX[d], y + 2 * DY[d]]);
    }
    // a few holes more, or it walks back out of every dead end
    for (let n = 0; n < SIDE * 2; n++) {
      const x = this.r.int(1, SIDE - 1);
      const y = this.r.int(1, SIDE - 1);
      if ((x + y) % 2) m[y][x] = false;
    }
    return m;
  }

  step(sound: OldSound, dt: number) {
    if (sound.beat) this.lit = 1.35;
    this.lit += (CALM - this.lit) * Math.min(1, dt * 5);
    const pace = 1.15 + sound.bass * 2.2;
    if (Math.abs(this.turnTo - this.angle) > 0.001) {
      const by = dt * pace * 2.1;
      this.angle =
        this.turnTo > this.angle
          ? Math.min(this.turnTo, this.angle + by)
          : Math.max(this.turnTo, this.angle - by);
    } else {
      this.gone += dt * pace;
      if (this.gone >= 1) {
        this.gone -= 1;
        this.cx += DX[this.dir];
        this.cy += DY[this.dir];
        this.choose();
      }
    }
    this.draw();
  }

  private choose() {
    const back = (this.dir + 2) % 4;
    const ways = [0, 1, 2, 3].filter(
      (d) => d !== back && this.free(this.cx + DX[d], this.cy + DY[d]),
    );
    const next = ways.length ? ways[this.r.int(0, ways.length)] : back;
    if (next === this.dir) return;
    this.gone = 0;
    const turn = (next - this.dir + 4) % 4;
    this.dir = next;
    this.turnTo = (Math.round(this.turnTo / QUARTER) + (turn === 3 ? -1 : turn)) * QUARTER;
  }

  private draw() {
    const { w, h, px, x: px0, y: py0 } = this;
    const dx = Math.cos(this.angle);
    const dy = Math.sin(this.angle);
    const planeX = -dy * WIDE;
    const planeY = dx * WIDE;
    const tall = w / (2 * WIDE); // a cell is as high as it's wide
    const half = h / 2;
    for (let sy = 0; sy < h; sy++) {
      const below = sy + 0.5 - half;
      if (Math.abs(below) < 0.5) continue;
      const dist = (tall * 0.5) / Math.abs(below);
      const shade = this.fog(dist);
      const tex = below > 0 ? WOOD : CEILING;
      let fx = px0 + dist * (dx - planeX);
      let fy = py0 + dist * (dy - planeY);
      const sx = (dist * 2 * planeX) / w;
      const sy2 = (dist * 2 * planeY) / w;
      const row = sy * w;
      for (let sxx = 0; sxx < w; sxx++) {
        const u = Math.floor((fx - Math.floor(fx)) * TEX) & (TEX - 1);
        const v = Math.floor((fy - Math.floor(fy)) * TEX) & (TEX - 1);
        px[row + sxx] = dim(tex[v * TEX + u], shade);
        fx += sx;
        fy += sy2;
      }
    }
    for (let sx = 0; sx < w; sx++) {
      const cam = (2 * (sx + 0.5)) / w - 1;
      const rx = dx + planeX * cam;
      const ry = dy + planeY * cam;
      let mx = Math.floor(px0);
      let my = Math.floor(py0);
      const ddx = rx === 0 ? 1e9 : Math.abs(1 / rx);
      const ddy = ry === 0 ? 1e9 : Math.abs(1 / ry);
      let sideX = (rx < 0 ? px0 - mx : mx + 1 - px0) * ddx;
      let sideY = (ry < 0 ? py0 - my : my + 1 - py0) * ddy;
      let sideways = false;
      for (let n = 0; n < 64; n++) {
        if (sideX < sideY) {
          sideX += ddx;
          mx += rx < 0 ? -1 : 1;
          sideways = false;
        } else {
          sideY += ddy;
          my += ry < 0 ? -1 : 1;
          sideways = true;
        }
        if (!this.free(mx, my)) break;
      }
      const dist = Math.max(0.05, sideways ? sideY - ddy : sideX - ddx);
      const hit = sideways ? px0 + dist * rx : py0 + dist * ry;
      const u = hit - Math.floor(hit);
      const high = tall / dist;
      const top = half - high / 2;
      const picture = this.pictureOn(mx, my, sideways ? (ry < 0 ? 0 : 2) : rx < 0 ? 1 : 3);
      const shade = this.fog(dist) * (sideways ? 0.8 : 1);
      // read the right way round from every side
      const across = (sideways && ry < 0) || (!sideways && rx > 0) ? u : 1 - u;
      const bu = Math.min(TEX - 1, Math.max(0, Math.floor(across * TEX)));
      for (
        let sy = Math.max(0, Math.floor(top));
        sy < Math.min(h, Math.floor(top + high) + 1);
        sy++
      ) {
        const v = (sy + 0.5 - top) / high;
        if (v < 0 || v >= 1) continue;
        const c = picture ? framed(picture, across, v) : -1;
        px[sy * w + sx] = dim(c < 0 ? BRICK[Math.floor(v * TEX) * TEX + bu] : c, shade);
      }
    }
  }

  private fog(dist: number) {
    return Math.min(1.15, this.lit / (1 + dist * dist * 0.055));
  }

  private pictureOn(x: number, y: number, side: number): OldPicture | null {
    if (!this.pictures.length) return null;
    const n = (x * 7349 + y * 9151 + side * 3571 + this.seed) & 0x7fffffff;
    return n % 3 ? null : this.pictures[Math.floor(n / 3) % this.pictures.length];
  }
}

/** -1: beside the picture, so the bricks show */
function framed(p: OldPicture, u: number, v: number) {
  const a = (u - 0.2) / 0.6;
  const b = (v - 0.18) / 0.6;
  if (a < -0.06 || b < -0.06 || a >= 1.06 || b >= 1.06) return -1;
  if (a < 0 || b < 0 || a >= 1 || b >= 1) return a < -0.03 || b < -0.03 ? 0xe8c060 : 0x9a6e22;
  return p.px[Math.floor(b * p.h) * p.w + Math.floor(a * p.w)];
}
