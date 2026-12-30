/**
 * draws the map and takes the pointer. one canvas, drawn again only when
 * something moved, so thousands of artists cost nothing while you read.
 */

import type { Camera, Room } from './camera';
import type { Dot, Scene } from './scene';

import { between, fit, Grid, NameRoom, toScreen, toWorld, zoomAt } from './camera';
import { hueOf, initial, neighbours } from './scene';

export type LinkMode = 'none' | 'strong' | 'all';

export interface Look {
  /** three numbers for rgba(), as the theme's tokens have them */
  ink: string;
  accent: string;
  gold: string;
  ground: string;
  light: boolean;
  font: string;
}

export interface StageWords {
  /** the name of an island, and a smaller line under it */
  island(scene: Scene, island: number): { title: string; under: string };
}

export interface StageEvents {
  onHover(dot: number, x: number, y: number): void;
  onPick(dot: number): void;
  onMenu(dot: number, x: number, y: number): void;
  /** pictures of these are worth having now */
  onWant(dots: number[]): void;
}

/** what's lit. null: everybody */
export interface Focus {
  selected: number;
  path: number[] | null;
  /** only these count, by genre or by "on your watchlist" */
  lit: Uint8Array | null;
  links: LinkMode;
}

const FLIGHT_MS = 620;
const MORPH_MS = 900;
/** from this size on a dot shows its artist: sooner where there are only a few */
const PICTURE_FROM = 13;
const A_FEW = 600;
const PICTURE_FROM_OF_FEW = 9;
const PICTURES_KEPT = 320;
const SPRITE = 144;
const STAMP = 40;
/** numbers in one stroke: four make a line */
const A_STROKE = 1200;
const NOBODY = -1;

const calm = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;

export class Stage {
  scene: Scene | null = null;
  cam: Camera = { x: 0, y: 0, k: 1 };
  room: Room = { width: 1, height: 1, left: 0, right: 0, top: 0, bottom: 0 };

  private readonly ctx: CanvasRenderingContext2D | null;
  private look: Look | null = null;
  private focus: Focus = { selected: NOBODY, path: null, lit: null, links: 'strong' };
  private hovered = NOBODY;

  private xs = new Float32Array(0);
  private ys = new Float32Array(0);
  private rs = new Float32Array(0);
  private fromX = new Float32Array(0);
  private fromY = new Float32Array(0);
  private fromR = new Float32Array(0);
  private toR = new Float32Array(0);
  private grid: Grid | null = null;
  private byIsland: number[][] = [];
  private bySize: number[] = [];
  private strong = 0;
  private pictureFrom = PICTURE_FROM;
  private limits: [number, number] = [0.5, 100];

  private morphAt = -1;
  private flight: { from: Camera; to: Camera; at: number } | null = null;
  private frame = 0;
  private movedAt = 0;
  private stopped = false;

  private readonly sprites = new Map<string, HTMLCanvasElement | 'loading' | 'none'>();
  private readonly stamps = new Map<string, HTMLCanvasElement>();
  private readonly labels = new Map<string, HTMLCanvasElement>();
  private readonly widths = new Map<string, number>();

  private readonly held = new Map<number, { x: number; y: number }>();
  private drag: { x: number; y: number; far: number; pinch: number; menu: boolean } | null = null;
  private press = 0;
  private readonly off: (() => void)[] = [];

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly events: StageEvents,
    private readonly words: StageWords,
    private readonly pictureUrl: (url: string) => string,
  ) {
    this.ctx = canvas.getContext('2d');
    this.listen();
  }

  // ── what to show ──────────────────────────────────────────────────────────

  setLook(look: Look) {
    this.look = look;
    this.stamps.clear();
    this.labels.clear();
    this.widths.clear();
    this.draw();
  }

  setRoom(room: Room) {
    const first = this.room.width <= 1;
    const wasWhole = this.scene !== null && !this.flight && this.isWhole();
    this.room = room;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const [w, h] = [Math.round(room.width * dpr), Math.round(room.height * dpr)];
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    if (this.scene) {
      this.measure();
      if (first || wasWhole) this.cam = this.whole();
    }
    // a canvas that was just resized is empty until it's drawn: no blink
    this.paint();
  }

  /** another map. whoever is on both walks over from where they were */
  setScene(scene: Scene, sizes?: number[]) {
    const old = new Map<string, number>();
    if (this.scene) this.scene.dots.forEach((d, i) => old.set(d.key, i));
    const [ox, oy, or] = [this.xs, this.ys, this.rs];
    const n = scene.dots.length;
    const same = this.scene;
    this.scene = scene;
    this.hovered = NOBODY;
    this.focus = { ...this.focus, selected: NOBODY, path: null, lit: null };
    this.toR = Float32Array.from(sizes ?? scene.dots.map((d) => d.size));
    this.fromX = new Float32Array(n);
    this.fromY = new Float32Array(n);
    this.fromR = new Float32Array(n);
    this.byIsland = scene.islands.map(() => []);
    scene.dots.forEach((d, i) => {
      this.byIsland[d.island]?.push(i);
      const was = old.get(d.key);
      const home = scene.islands[d.island];
      this.fromX[i] = was === undefined ? (home?.x ?? 0) : ox[was];
      this.fromY[i] = was === undefined ? (home?.y ?? 0) : oy[was];
      this.fromR[i] = was === undefined ? 0 : or[was];
    });
    this.bySize = scene.dots.map((_, i) => i).sort((p, q) => this.toR[q] - this.toR[p]);
    const w = [...scene.links.w].sort((p, q) => q - p);
    this.strong = w[Math.min(w.length - 1, 1400)] ?? 0;
    this.pictureFrom = n <= A_FEW ? PICTURE_FROM_OF_FEW : PICTURE_FROM;
    this.measure();
    const to = this.whole();
    if (same && !calm()) this.fly(to);
    else {
      this.flight = null;
      this.cam = to;
    }
    this.morph();
  }

  /** the same people in the same places, only what's known about them changed */
  swapDots(scene: Scene) {
    // the pictures that came meanwhile are kept
    this.scene?.dots.forEach((d, i) => (scene.dots[i].pic ??= d.pic));
    this.scene = scene;
    this.draw();
  }

  setSizes(sizes: number[]) {
    if (!this.scene) return;
    this.settle();
    this.fromX = this.xs.slice();
    this.fromY = this.ys.slice();
    this.fromR = this.rs.slice();
    this.toR = Float32Array.from(sizes);
    this.bySize.sort((p, q) => this.toR[q] - this.toR[p]);
    this.morph();
  }

  setFocus(focus: Partial<Focus>) {
    this.focus = { ...this.focus, ...focus };
    this.draw();
  }

  /** a picture came, or there is none */
  pictureCame() {
    this.draw();
  }

  // ── where to look ─────────────────────────────────────────────────────────

  whole(): Camera {
    const scene = this.scene;
    if (!scene) return this.cam;
    const rounds = scene.islands.filter((i) => i.r > 0);
    const out = scene.dots.map((d) => ({ x: d.x, y: d.y, r: d.size }));
    return fit(rounds.length ? [...rounds, ...out] : out, this.room, this.limits[1] / 2);
  }

  private isWhole() {
    const to = this.whole();
    return (
      Math.abs(Math.log(this.cam.k / to.k)) < 0.02 &&
      Math.hypot(this.cam.x - to.x, this.cam.y - to.y) * this.cam.k < 4
    );
  }

  fitAll() {
    this.fly(this.whole());
  }

  fitDots(dots: number[]) {
    if (!this.scene || !dots.length) return;
    const rounds = dots.map((i) => {
      const d = this.scene!.dots[i];
      return { x: d.x, y: d.y, r: d.size * 2.2 };
    });
    this.fly(fit(rounds, this.room, this.limits[1] * 0.5));
  }

  flyToDot(i: number) {
    const d = this.scene?.dots[i];
    if (!d) return;
    const k = Math.min(this.limits[1], Math.max(this.cam.k, 26 / Math.max(d.size, 0.3)));
    this.fly({ x: d.x, y: d.y, k });
  }

  flyToIsland(g: number) {
    const island = this.scene?.islands[g];
    if (!island) return;
    if (island.r > 0) this.fly(fit([island], this.room, this.limits[1] * 0.5));
    else this.fitDots(this.byIsland[g] ?? []);
  }

  zoomBy(by: number) {
    const m = { x: 0, y: 0 };
    const seen = toScreen(this.cam, this.room, this.cam.x, this.cam.y);
    m.x = seen.x;
    m.y = seen.y;
    this.fly(zoomAt(this.flight?.to ?? this.cam, this.room, m, by, this.limits), 260);
  }

  /** the island in the middle of the screen, when we're close enough to one */
  islandInView(): number {
    const scene = this.scene;
    if (!scene) return NOBODY;
    let best = NOBODY;
    let least = Infinity;
    scene.islands.forEach((island, g) => {
      const off = Math.hypot(island.x - this.cam.x, island.y - this.cam.y);
      if (off < Math.max(island.r, 1) && off < least) [best, least] = [g, off];
    });
    return best;
  }

  private fly(to: Camera, ms = FLIGHT_MS) {
    if (calm()) {
      this.flight = null;
      this.cam = to;
    } else {
      this.flight = { from: this.cam, to, at: performance.now() };
      this.flightMs = ms;
    }
    this.draw();
  }

  private flightMs = FLIGHT_MS;

  private measure() {
    const whole = fit(
      this.scene!.dots.map((d) => ({ x: d.x, y: d.y, r: d.size })),
      this.room,
    );
    // from a bit further out than everything, to one artist filling a good part of the screen
    this.limits = [Math.max(whole.k * 0.6, 1e-3), Math.max(whole.k * 1.2, 110)];
  }

  // ── moving ────────────────────────────────────────────────────────────────

  private morph() {
    this.morphAt = calm() ? -1 : performance.now();
    if (this.morphAt < 0) this.settle();
    else this.step(0);
    this.draw();
  }

  private settle() {
    this.morphAt = -1;
    this.step(1);
    this.grid = new Grid(this.xs, this.ys, this.rs);
  }

  private step(t: number) {
    const dots = this.scene!.dots;
    const s = 1 - (1 - t) ** 3;
    if (this.xs.length !== dots.length || this.xs === this.fromX) {
      this.xs = new Float32Array(dots.length);
      this.ys = new Float32Array(dots.length);
      this.rs = new Float32Array(dots.length);
      this.grid = null;
    }
    for (let i = 0; i < dots.length; i++) {
      this.xs[i] = this.fromX[i] + (dots[i].x - this.fromX[i]) * s;
      this.ys[i] = this.fromY[i] + (dots[i].y - this.fromY[i]) * s;
      this.rs[i] = this.fromR[i] + (this.toR[i] - this.fromR[i]) * s;
    }
  }

  private draw() {
    if (this.frame || this.stopped) return;
    this.frame = requestAnimationFrame((now) => {
      this.frame = 0;
      let more = false;
      if (this.morphAt >= 0) {
        const t = (now - this.morphAt) / MORPH_MS;
        if (t >= 1) this.settle();
        else {
          this.step(Math.max(0, t));
          more = true;
        }
      }
      if (this.flight) {
        const t = (now - this.flight.at) / this.flightMs;
        this.cam = between(this.flight.from, this.flight.to, t);
        this.movedAt = now;
        if (t >= 1) this.flight = null;
        else more = true;
      }
      this.paint(now);
      // once more when it's quiet: the fine lines and the pictures
      if (more || now - this.movedAt < 160) this.draw();
    });
  }

  // ── painting ──────────────────────────────────────────────────────────────

  private paint(now = performance.now()) {
    const { ctx, look, scene, room, cam } = this;
    if (!ctx || !look || !scene) return;
    const dpr = this.canvas.width / Math.max(1, room.width);
    const quiet = now - this.movedAt >= 120 && this.morphAt < 0 && !this.flight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, room.width, room.height);
    const { x: ox, y: oy } = toScreen(cam, room, 0, 0);
    const k = cam.k;
    const { focus } = this;
    const about = focus.selected >= 0 ? focus.selected : this.hovered;
    const lit = this.whoIsLit(about);

    this.paintGround(ctx, look, scene, ox, oy, k);
    if (focus.links !== 'none') this.paintLinks(ctx, look, scene, ox, oy, k, lit !== null, quiet);
    if (about >= 0 && !focus.path) this.paintNear(ctx, look, scene, about, ox, oy, k);
    if (focus.path) this.paintPath(ctx, look, focus.path, ox, oy, k);
    this.paintDots(ctx, look, scene, ox, oy, k, lit, quiet);
    this.paintNames(ctx, look, scene, ox, oy, k, lit, about);
  }

  /** who's bright right now: a path, somebody with their neighbours, a genre. null: all of them */
  private whoIsLit(about: number): Uint8Array | null {
    const { scene, focus } = this;
    if (focus.path) {
      const lit = new Uint8Array(scene!.dots.length);
      for (const i of focus.path) lit[i] = 1;
      return lit;
    }
    if (about >= 0) {
      const lit = new Uint8Array(scene!.dots.length);
      lit[about] = 1;
      for (const { to } of neighbours(scene!)[about]) lit[to] = 1;
      return lit;
    }
    return focus.lit;
  }

  private colour(look: Look, scene: Scene, island: number, alpha = 1) {
    if (island < 0 || island === scene.loose) return `rgba(${look.ink}, ${0.5 * alpha})`;
    const hue = hueOf(scene.islands[island].hue);
    return look.light ? `hsla(${hue}, 58%, 43%, ${alpha})` : `hsla(${hue}, 68%, 64%, ${alpha})`;
  }

  private paintGround(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    ox: number,
    oy: number,
    k: number,
  ) {
    const { width, height } = this.room;
    scene.islands.forEach((island, g) => {
      const r = island.r * k;
      if (r < 2) return;
      const [x, y] = [island.x * k + ox, island.y * k + oy];
      if (x + r < 0 || y + r < 0 || x - r > width || y - r > height) return;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 7);
      ctx.fillStyle = this.colour(look, scene, g, look.light ? 0.1 : 0.085);
      ctx.fill();
      ctx.strokeStyle = this.colour(look, scene, g, look.light ? 0.28 : 0.2);
      ctx.lineWidth = 1;
      ctx.stroke();
    });
  }

  private paintLinks(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    ox: number,
    oy: number,
    k: number,
    dimmed: boolean,
    quiet: boolean,
  ) {
    const { a, b, w } = scene.links;
    const all = this.focus.links === 'all' && quiet;
    const least = all ? -1 : this.strong;
    const { width, height } = this.room;
    const lines: number[] = [];
    for (let i = 0; i < a.length && lines.length < 96_000; i++) {
      if (w[i] < least) continue;
      const x0 = this.xs[a[i]] * k + ox;
      const y0 = this.ys[a[i]] * k + oy;
      const x1 = this.xs[b[i]] * k + ox;
      const y1 = this.ys[b[i]] * k + oy;
      if (Math.max(x0, x1) < 0 || Math.max(y0, y1) < 0) continue;
      if (Math.min(x0, x1) > width || Math.min(y0, y1) > height) continue;
      lines.push(x0, y0, x1, y1);
    }
    // the more there are, the fainter each is
    const alpha = Math.max(0.03, Math.min(0.16, 360 / Math.max(lines.length, 1)));
    ctx.strokeStyle = `rgba(${look.ink}, ${dimmed ? alpha * 0.4 : alpha})`;
    ctx.lineWidth = 1;
    // one path of ten thousand lines takes a browser far longer than fifty short ones
    for (let from = 0; from < lines.length; from += A_STROKE) {
      ctx.beginPath();
      for (let i = from; i < Math.min(from + A_STROKE, lines.length); i += 4) {
        ctx.moveTo(lines[i], lines[i + 1]);
        ctx.lineTo(lines[i + 2], lines[i + 3]);
      }
      ctx.stroke();
    }
  }

  private paintNear(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    about: number,
    ox: number,
    oy: number,
    k: number,
  ) {
    const some = neighbours(scene)[about];
    const most = some[0]?.w || 1;
    const [x, y] = [this.xs[about] * k + ox, this.ys[about] * k + oy];
    for (const { to, w } of some) {
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(this.xs[to] * k + ox, this.ys[to] * k + oy);
      ctx.strokeStyle = this.colour(
        look,
        scene,
        scene.dots[to].island,
        0.25 + 0.55 * Math.sqrt(w / most),
      );
      ctx.lineWidth = 0.8 + 1.6 * (w / most);
      ctx.stroke();
    }
  }

  private paintPath(
    ctx: CanvasRenderingContext2D,
    look: Look,
    path: number[],
    ox: number,
    oy: number,
    k: number,
  ) {
    ctx.beginPath();
    path.forEach((i, n) => {
      const [x, y] = [this.xs[i] * k + ox, this.ys[i] * k + oy];
      if (n) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    });
    ctx.lineJoin = 'round';
    ctx.strokeStyle = `rgba(${look.accent}, 0.25)`;
    ctx.lineWidth = 9;
    ctx.stroke();
    ctx.strokeStyle = `rgb(${look.accent})`;
    ctx.lineWidth = 2.5;
    ctx.stroke();
  }

  /** drawn fainter: not in the library on a map of others, or yours on the map of who's missing */
  private faint(scene: Scene, d: Dot) {
    if (scene.view === 'new') return d.role === 'mine';
    if (scene.view === 'near' || scene.view === 'genre') return false;
    return d.id === null && !d.watched && d.role !== 'center';
  }

  private paintDots(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    ox: number,
    oy: number,
    k: number,
    lit: Uint8Array | null,
    quiet: boolean,
  ) {
    const { width, height } = this.room;
    const { dots } = scene;
    const large: number[] = [];
    // the biggest last, so they lie on top while everybody is on the way
    for (let n = this.bySize.length - 1; n >= 0; n--) {
      const i = this.bySize[n];
      const x = this.xs[i] * k + ox;
      const y = this.ys[i] * k + oy;
      const r = Math.max(this.rs[i] * k, 0.7);
      if (x + r < 0 || y + r < 0 || x - r > width || y - r > height) continue;
      if (r >= this.pictureFrom || i === this.focus.selected) {
        large.push(i);
        continue;
      }
      const d = dots[i];
      ctx.globalAlpha = (lit && !lit[i] ? 0.13 : 1) * (this.faint(scene, d) ? 0.45 : 1);
      const stamp = this.stamp(
        d.role === 'new' ? `rgb(${look.gold})` : this.colour(look, scene, d.island),
      );
      // cut a bit larger than the dot, for a soft edge
      const half = (r * STAMP) / (STAMP - 2);
      ctx.drawImage(stamp, x - half, y - half, half * 2, half * 2);
      if (r > 4 && (d.watched || d.role === 'center') && (!lit || lit[i])) large.push(~i);
    }
    ctx.globalAlpha = 1;
    const want: number[] = [];
    for (const one of large) {
      const i = one < 0 ? ~one : one;
      const x = this.xs[i] * k + ox;
      const y = this.ys[i] * k + oy;
      const r = Math.max(this.rs[i] * k, i === this.focus.selected ? 7 : 0.7);
      if (one >= 0) this.paintLarge(ctx, look, scene, i, x, y, r, lit, want);
      this.paintRing(ctx, look, scene, i, x, y, r);
    }
    if (quiet && want.length) this.events.onWant(want.reverse().slice(0, 60));
  }

  private paintLarge(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    i: number,
    x: number,
    y: number,
    r: number,
    lit: Uint8Array | null,
    want: number[],
  ) {
    const d = scene.dots[i];
    ctx.globalAlpha = lit && !lit[i] ? 0.16 : 1;
    // solid first, so no line shines through somebody without a picture
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 7);
    ctx.fillStyle = look.ground;
    ctx.fill();
    ctx.fillStyle =
      d.role === 'new'
        ? `rgba(${look.gold}, 0.3)`
        : this.colour(look, scene, d.island, this.faint(scene, d) ? 0.2 : 0.36);
    ctx.fill();
    const sprite = r >= this.pictureFrom ? this.sprite(d) : null;
    if (sprite) {
      ctx.globalAlpha *= this.faint(scene, d) ? 0.72 : 1;
      ctx.drawImage(sprite, x - r, y - r, r * 2, r * 2);
      ctx.globalAlpha = lit && !lit[i] ? 0.16 : 1;
    } else if (r >= this.pictureFrom) {
      if (d.pic === undefined) want.push(i);
      ctx.fillStyle = `rgba(${look.ink}, 0.75)`;
      ctx.font = `700 ${Math.round(r * 0.72)}px ${look.font}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(initial(d.name), x, y + r * 0.05);
    }
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 7);
    ctx.strokeStyle =
      d.role === 'new'
        ? `rgba(${look.gold}, 0.95)`
        : this.colour(look, scene, d.island, this.faint(scene, d) ? 0.5 : 1);
    ctx.lineWidth = Math.min(3, Math.max(1, r * 0.07));
    ctx.stroke();
    ctx.globalAlpha = 1;
  }

  private paintRing(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    i: number,
    x: number,
    y: number,
    r: number,
  ) {
    const d = scene.dots[i];
    const picked = i === this.focus.selected;
    if (!picked && !d.watched && d.role !== 'center') return;
    ctx.beginPath();
    ctx.arc(x, y, r + (picked ? 4 : 2.2), 0, 7);
    ctx.strokeStyle = picked ? `rgb(${look.ink})` : `rgba(${look.accent}, 0.95)`;
    ctx.lineWidth = picked ? 2.5 : 1.6;
    ctx.stroke();
  }

  private paintNames(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    ox: number,
    oy: number,
    k: number,
    lit: Uint8Array | null,
    about: number,
  ) {
    const taken = new NameRoom();
    const { width, height } = this.room;
    let left = 160;
    const name = (i: number, sure: boolean) => {
      const x = this.xs[i] * k + ox;
      const y = this.ys[i] * k + oy;
      const r = this.rs[i] * k;
      if (x < -60 || y < -20 || x > width + 60 || y > height + 30) return;
      const px = Math.round(Math.min(15, Math.max(11, 9 + r * 0.14)));
      const text = this.short(ctx, look, scene.dots[i].name, px, Math.max(150, r * 2.6));
      const half = this.widthOf(ctx, look, text, px) / 2 + 3;
      const at = y + r + px + 3;
      if (!taken.take(x - half, at - px, x + half, at + 4) && !sure) return;
      left--;
      ctx.globalAlpha = lit && !lit[i] ? 0.25 : 0.94;
      this.label(ctx, look, text, x, at, px, 600, 3.5);
      ctx.globalAlpha = 1;
    };
    if (about >= 0) {
      name(about, true);
      for (const { to } of neighbours(scene)[about].slice(0, 24)) name(to, false);
    }
    if (this.focus.path) for (const i of this.focus.path) name(i, true);
    // a group's name gives way to whoever is picked
    if (this.morphAt < 0) this.paintIslandNames(ctx, look, scene, ox, oy, k, lit !== null, taken);
    for (const i of this.bySize) {
      if (left <= 0 || this.rs[i] * k < 8.5) break;
      if (i !== about && (!lit || lit[i])) name(i, false);
    }
  }

  private paintIslandNames(
    ctx: CanvasRenderingContext2D,
    look: Look,
    scene: Scene,
    ox: number,
    oy: number,
    k: number,
    dimmed: boolean,
    taken: NameRoom,
  ) {
    const { width, height } = this.room;
    const order = scene.islands
      .map((_, g) => g)
      .sort((p, q) => scene.islands[q].r - scene.islands[p].r);
    for (const g of order) {
      const island = scene.islands[g];
      const r = island.r * k;
      if (r < 17) continue;
      // close up the artists speak for themselves: the name goes to the edge and away
      const alpha = Math.min(1, Math.max(0, (400 - r) / 140)) * (dimmed ? 0.3 : 1);
      if (alpha <= 0) continue;
      const [x, y] = [island.x * k + ox, island.y * k + oy];
      if (x + r < 0 || y + r < 0 || x - r > width || y - r > height) continue;
      const { title, under } = this.words.island(scene, g);
      const px = Math.round(Math.min(26, Math.max(11.5, 8 + r * 0.115)));
      const wide = this.widthOf(ctx, look, title, px, 800);
      const line = r > 60 && under ? this.short(ctx, look, under, 12, r * 1.7) : '';
      const at = y - (line ? 4 : -px * 0.36);
      const half = Math.max(wide, line ? this.widthOf(ctx, look, line, 12) : 0) / 2 + 4;
      if (!taken.take(x - half, at - px, x + half, at + (line ? 21 : 4))) continue;
      ctx.globalAlpha = alpha;
      this.label(ctx, look, title, x, at, px, 800, 5);
      if (line) this.label(ctx, look, line, x, at + 17, 12, 600, 4);
      ctx.globalAlpha = 1;
    }
  }

  /** a name with its outline, drawn once and put down from then on: text is what takes longest */
  private label(
    ctx: CanvasRenderingContext2D,
    look: Look,
    text: string,
    x: number,
    y: number,
    px: number,
    weight: number,
    outline: number,
  ) {
    const dpr = this.canvas.width / Math.max(1, this.room.width);
    const key = `${px}|${weight}|${dpr}|${text}`;
    let made = this.labels.get(key);
    if (!made) {
      if (this.labels.size > 900) this.labels.clear();
      made = document.createElement('canvas');
      made.width = Math.ceil((this.widthOf(ctx, look, text, px, weight) + outline * 2) * dpr);
      made.height = Math.ceil(px * 1.7 * dpr);
      const pen = made.getContext('2d');
      if (pen) {
        pen.scale(dpr, dpr);
        pen.font = `${weight} ${px}px ${look.font}`;
        pen.textBaseline = 'alphabetic';
        pen.lineJoin = 'round';
        pen.strokeStyle = look.ground;
        pen.lineWidth = outline;
        pen.strokeText(text, outline, px * 1.2);
        pen.fillStyle = `rgb(${look.ink})`;
        pen.fillText(text, outline, px * 1.2);
      }
      this.labels.set(key, made);
    }
    const wide = made.width / dpr;
    // on whole pixels, or the letters blur
    const left = Math.round((x - wide / 2) * dpr) / dpr;
    const top = Math.round((y - px * 1.2) * dpr) / dpr;
    ctx.drawImage(made, left, top, wide, made.height / dpr);
  }

  private widthOf(
    ctx: CanvasRenderingContext2D,
    look: Look,
    text: string,
    px: number,
    weight = 600,
  ) {
    // measured once at 100 px: asking the canvas for every name of every frame is slow
    const key = `${weight}${text}`;
    let wide = this.widths.get(key);
    if (wide === undefined) {
      ctx.font = `${weight} 100px ${look.font}`;
      wide = ctx.measureText(text).width;
      this.widths.set(key, wide);
    }
    return (wide * px) / 100;
  }

  private short(
    ctx: CanvasRenderingContext2D,
    look: Look,
    text: string,
    px: number,
    room: number,
  ): string {
    if (this.widthOf(ctx, look, text, px) <= room) return text;
    const letters = Array.from(text);
    const keep = Math.max(
      3,
      Math.floor((letters.length * room) / this.widthOf(ctx, look, text, px)) - 1,
    );
    return `${letters.slice(0, keep).join('').trimEnd()}…`;
  }

  // ── pictures ──────────────────────────────────────────────────────────────

  /** a dot in one colour, ready to be put down a thousand times */
  private stamp(colour: string): HTMLCanvasElement {
    let made = this.stamps.get(colour);
    if (!made) {
      made = document.createElement('canvas');
      made.width = made.height = STAMP;
      const ctx = made.getContext('2d');
      if (ctx) {
        ctx.beginPath();
        ctx.arc(STAMP / 2, STAMP / 2, STAMP / 2 - 1, 0, 7);
        ctx.fillStyle = colour;
        ctx.fill();
      }
      this.stamps.set(colour, made);
    }
    return made;
  }

  private sprite(d: Dot): HTMLCanvasElement | null {
    if (!d.pic) return null;
    const had = this.sprites.get(d.pic);
    if (had instanceof HTMLCanvasElement) {
      // the ones in use stay, the ones long gone make room
      this.sprites.delete(d.pic);
      this.sprites.set(d.pic, had);
      return had;
    }
    if (!had) this.load(d.pic);
    return null;
  }

  private load(url: string) {
    this.sprites.set(url, 'loading');
    const image = new Image();
    image.decoding = 'async';
    image.addEventListener('load', () => {
      if (this.stopped) return;
      this.sprites.set(url, round(image) ?? 'none');
      for (const [old, sprite] of this.sprites) {
        if (this.sprites.size <= PICTURES_KEPT) break;
        if (sprite !== 'loading') this.sprites.delete(old);
      }
      this.draw();
    });
    image.addEventListener('error', () => this.sprites.set(url, 'none'));
    image.src = this.pictureUrl(url);
  }

  // ── the pointer ───────────────────────────────────────────────────────────

  dotAt(x: number, y: number, slack = 5): number {
    if (!this.grid || !this.scene) return NOBODY;
    const at = toWorld(this.cam, this.room, x, y);
    const { lit } = this.focus;
    return this.grid.at(at.x, at.y, slack / this.cam.k, (i) => !lit || lit[i] === 1);
  }

  private listen() {
    const on = <K extends keyof HTMLElementEventMap>(
      type: K,
      does: (e: HTMLElementEventMap[K]) => void,
      options?: AddEventListenerOptions,
    ) => {
      this.canvas.addEventListener(type, does, options);
      this.off.push(() => this.canvas.removeEventListener(type, does, options));
    };
    on('pointerdown', (e) => this.down(e));
    on('pointermove', (e) => this.move(e));
    on('pointerup', (e) => this.up(e, true));
    on('pointercancel', (e) => this.up(e, false));
    on('pointerleave', () => this.hover(NOBODY, 0, 0));
    on('dblclick', (e) => {
      const at = this.place(e);
      this.fly(zoomAt(this.cam, this.room, at, 2.4, this.limits), 320);
    });
    on('contextmenu', (e) => {
      e.preventDefault();
      const at = this.place(e);
      const dot = this.dotAt(at.x, at.y);
      if (dot >= 0) this.events.onMenu(dot, at.x, at.y);
    });
    on(
      'wheel',
      (e) => {
        e.preventDefault();
        // a mouse wheel counts lines in some browsers; a pinch on a touchpad comes with ctrl
        const by = e.deltaY * (e.deltaMode === 1 ? 32 : 1) * (e.ctrlKey ? 4 : 1);
        this.flight = null;
        this.cam = zoomAt(this.cam, this.room, this.place(e), 0.9985 ** by, this.limits);
        this.moved();
      },
      { passive: false },
    );
  }

  private place(e: MouseEvent) {
    const box = this.canvas.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top };
  }

  private moved() {
    this.movedAt = performance.now();
    this.hover(NOBODY, 0, 0);
    this.draw();
  }

  private spread() {
    const [a, b] = [...this.held.values()];
    return b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
  }

  private centre() {
    let [x, y] = [0, 0];
    for (const p of this.held.values()) {
      x += p.x / this.held.size;
      y += p.y / this.held.size;
    }
    return { x, y };
  }

  private down(e: PointerEvent) {
    if (e.button > 0) return;
    this.canvas.setPointerCapture?.(e.pointerId);
    this.held.set(e.pointerId, this.place(e));
    this.flight = null;
    const c = this.centre();
    this.drag = {
      ...c,
      far: this.held.size > 1 ? 99 : 0,
      pinch: this.spread(),
      menu: false,
    };
    clearTimeout(this.press);
    if (e.pointerType !== 'mouse' && this.held.size === 1) {
      // a finger has no right button: holding still opens the menu
      this.press = window.setTimeout(() => {
        const dot = this.dotAt(c.x, c.y, 12);
        if (!this.drag || this.drag.far > 8 || dot < 0) return;
        this.drag.menu = true;
        this.events.onMenu(dot, c.x, c.y);
      }, 480);
    }
  }

  private move(e: PointerEvent) {
    const at = this.place(e);
    if (!this.drag || !this.held.has(e.pointerId)) {
      if (e.pointerType === 'mouse') this.hover(this.dotAt(at.x, at.y), at.x, at.y);
      return;
    }
    this.held.set(e.pointerId, at);
    const c = this.centre();
    const [dx, dy] = [c.x - this.drag.x, c.y - this.drag.y];
    this.drag.far += Math.hypot(dx, dy);
    if (this.drag.far < 4) return;
    this.cam = { ...this.cam, x: this.cam.x - dx / this.cam.k, y: this.cam.y - dy / this.cam.k };
    const spread = this.spread();
    if (spread && this.drag.pinch) {
      this.cam = zoomAt(this.cam, this.room, c, spread / this.drag.pinch, this.limits);
    }
    this.drag = { ...this.drag, ...c, pinch: spread };
    this.moved();
  }

  private up(e: PointerEvent, clicked: boolean) {
    clearTimeout(this.press);
    if (!this.held.delete(e.pointerId)) return;
    const { drag } = this;
    if (this.held.size) {
      this.drag = { ...this.centre(), far: 99, pinch: this.spread(), menu: false };
      return;
    }
    this.drag = null;
    if (!clicked || !drag || drag.far > 6 || drag.menu) return;
    const at = this.place(e);
    this.events.onPick(this.dotAt(at.x, at.y, e.pointerType === 'mouse' ? 5 : 12));
  }

  private hover(dot: number, x: number, y: number) {
    const changed = dot !== this.hovered;
    if (!changed && dot < 0) return;
    this.hovered = dot;
    this.canvas.style.cursor = dot >= 0 ? 'pointer' : '';
    this.events.onHover(dot, x, y);
    if (changed) this.draw();
  }

  stop() {
    this.stopped = true;
    cancelAnimationFrame(this.frame);
    clearTimeout(this.press);
    for (const off of this.off) off();
    this.sprites.clear();
  }
}

/** a round picture, cut once: cutting it on every frame is what makes maps stutter */
function round(image: HTMLImageElement): HTMLCanvasElement | null {
  const [w, h] = [image.naturalWidth, image.naturalHeight];
  if (!w || !h) return null;
  const out = document.createElement('canvas');
  out.width = SPRITE;
  out.height = SPRITE;
  const ctx = out.getContext('2d');
  if (!ctx) return null;
  ctx.beginPath();
  ctx.arc(SPRITE / 2, SPRITE / 2, SPRITE / 2, 0, 7);
  ctx.clip();
  const side = Math.min(w, h);
  // portraits: the face is in the upper part
  ctx.drawImage(image, (w - side) / 2, (h - side) * 0.2, side, side, 0, 0, SPRITE, SPRITE);
  return out;
}
