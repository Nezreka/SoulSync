/**
 * the screensaver's canvas renderer: framework-free, one scene at a
 * time. everything is drawn in scene units (the scene is 1080 tall, the
 * width follows the screen's aspect) so a manifest means the same thing
 * at any size. ground layers all sit on the one bottom baseline and
 * mirror-tile sideways, so the scroll never ends and never shelves.
 */

import type { HolidayId } from './holidays';
import type { SaverWeather } from './weather';

import {
  SCENE_HEIGHT,
  type SceneDef,
  type SceneFog,
  type SceneLayer,
  type SceneSprite,
} from './scenes';

/** keep an offset inside one tile: (-tile, 0] */
export function wrapOffset(offset: number, tile: number): number {
  if (tile <= 0) return 0;
  const m = offset % tile;
  const r = m > 0 ? m - tile : m;
  return r === 0 ? 0 : r;
}

/** the x positions a tiled strip must be drawn at to cover [0, width) */
export function tileStarts(offset: number, tile: number, width: number): number[] {
  if (tile <= 0) return [0];
  const starts: number[] = [];
  for (let x = wrapOffset(offset, tile); x < width; x += tile) starts.push(x);
  return starts;
}

export interface TilePlacement {
  x: number;
  /** draw this tile mirrored, so its edge meets its neighbours' edges */
  flip: boolean;
}

/**
 * where a mirror-tiled strip's tiles go, and which of them draw flipped.
 * consecutive tiles alternate, and the parity is anchored to the strip's
 * own coordinates — the first tile's index in the strip, not its place
 * on screen — so a tile keeps its flip as it scrolls and the pattern is
 * periodic over two tiles, never popping at the wrap.
 */
export function mirrorTiles(offset: number, tile: number, width: number): TilePlacement[] {
  const starts = tileStarts(offset, tile, width);
  if (tile <= 0) return starts.map((x) => ({ x, flip: false }));
  const first = Math.round((starts[0] - offset) / tile);
  return starts.map((x, i) => ({ x, flip: (((first + i) % 2) + 2) % 2 === 1 }));
}

/**
 * one step of a sprite's travel, wrapped so it re-enters from the other
 * side once it has fully left: positions are centers, w is its width.
 */
export function spriteStep(x: number, speed: number, dt: number, w: number, width: number): number {
  const next = x + speed * dt;
  if (speed > 0 && next - w / 2 > width) return -w / 2;
  if (speed < 0 && next + w / 2 < 0) return width + w / 2;
  return next;
}

/** the drawn size of a layer whose height is set: width follows the art */
export function layerSize(
  img: { width: number; height: number },
  height: number,
): { w: number; h: number } {
  if (!img.height) return { w: height, h: height };
  return { w: (height * img.width) / img.height, h: height };
}

/** the drawn size of a sprite whose width is set */
export function spriteSize(
  img: { width: number; height: number },
  width: number,
): { w: number; h: number } {
  if (!img.width) return { w: width, h: width };
  return { w: width, h: (width * img.height) / img.width };
}

/** a small deterministic rng so a scene lays out the same every open */
export function seededRandom(seed: number): () => number {
  let s = seed >>> 0 || 1;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

export interface VariantPlacement {
  x: number;
  /** which art in the layer's cycle draws here */
  index: number;
}

/**
 * where a variant-cycled strip's tiles go. the cycle repeats with the
 * period of all its widths summed, anchored to the strip's own scroll
 * so a tile keeps its art as it crosses, exactly like mirrorTiles but
 * with a different picture in each slot instead of a flipped repeat.
 */
export function variantTiles(scroll: number, widths: number[], width: number): VariantPlacement[] {
  const n = widths.length;
  if (!n) return [];
  const period = widths.reduce((a, b) => a + b, 0);
  if (period <= 0) return [{ x: 0, index: 0 }];
  const cum = [0];
  for (let i = 0; i < n; i++) cum.push(cum[i] + widths[i]);
  const phase = ((scroll % period) + period) % period;
  let j = 0;
  while (j < n - 1 && phase >= cum[j + 1]) j++;
  let x = cum[j] - phase;
  let index = j;
  const out: VariantPlacement[] = [];
  while (x < width) {
    out.push({ x, index });
    x += widths[index];
    index = (index + 1) % n;
  }
  return out;
}

/**
 * keep a convoy of same-def sprites spaced: positions are centers on a
 * circular track (the scene plus one sprite width, the wrap distance),
 * distances are measured behind the leader, and any follower closer
 * than w + minGap to the one ahead is pushed back to exactly that.
 * order is preserved, so a faster car rides up behind a slower one and
 * queues instead of passing through it.
 */
export function enforceGap(
  xs: number[],
  w: number,
  width: number,
  minGap: number,
  dir: 1 | -1,
): number[] {
  const n = xs.length;
  const track = width + w;
  if (!n) return [];
  if (w <= 0 || track <= 0) return [...xs];
  // every path out of here hands back centers on the track, in
  // [-w/2, width + w/2): a convoy that never gets its gap enforced
  // (a lone car, a convoy too big for the track) still wraps instead
  // of driving off the edge of the world forever
  const normCenter = (v: number) => ((((v + w / 2) % track) + track) % track) - w / 2;
  if (n < 2 || minGap <= 0) return xs.map(normCenter);
  const minDist = w + minGap;
  if (minDist * n > track) return xs.map(normCenter);
  const norm = (v: number) => ((v % track) + track) % track;
  const us = xs.map((x) => norm(x + w / 2));
  let leader = 0;
  for (let i = 1; i < n; i++) {
    if (dir > 0 ? us[i] > us[leader] : us[i] < us[leader]) leader = i;
  }
  const lead = us[leader];
  const behind = us.map((u) => (dir > 0 ? norm(lead - u) : norm(u - lead)));
  const order = us.map((_, i) => i).sort((a, b) => behind[a] - behind[b]);
  for (let k = 1; k < n; k++) {
    const prev = order[k - 1];
    const cur = order[k];
    if (behind[cur] < behind[prev] + minDist) behind[cur] = behind[prev] + minDist;
  }
  return us.map((_, i) => norm(dir > 0 ? lead - behind[i] : lead + behind[i]) - w / 2);
}

/** the wait until a rare visitor's next crossing, rolled in [min, max] */
export function nextSpawnWait(rand: () => number, min: number, max: number): number {
  return min + rand() * Math.max(0, max - min);
}

/** a crossing sprite has fully left the scene */
export function heroExited(x: number, w: number, width: number, speed: number): boolean {
  if (speed > 0) return x - w / 2 > width;
  if (speed < 0) return x + w / 2 < 0;
  return false;
}

export interface Meteor {
  x: number;
  y: number;
  vx: number;
  vy: number;
  age: number;
  life: number;
}

/** a shooting star: fast, diagonal, somewhere in the upper sky */
export function spawnMeteor(rand: () => number, sceneW: number): Meteor {
  const speed = 700 + rand() * 450;
  const dir = rand() < 0.5 ? -1 : 1;
  const slope = 0.38 + rand() * 0.25;
  const norm = Math.sqrt(1 + slope * slope);
  return {
    x: sceneW * (0.15 + rand() * 0.7),
    y: SCENE_HEIGHT * (0.05 + rand() * 0.25),
    vx: (dir * speed) / norm,
    vy: (speed * slope) / norm,
    age: 0,
    life: 0.7 + rand() * 0.5,
  };
}

/** advance a meteor; null once it has burned out */
export function stepMeteor(m: Meteor, dt: number): Meteor | null {
  const age = m.age + dt;
  if (age >= m.life) return null;
  return { ...m, age, x: m.x + m.vx * dt, y: m.y + m.vy * dt };
}

/** brightness envelope: in fast, out slow, a sine over the life */
export function meteorAlpha(m: Meteor): number {
  return Math.sin(Math.PI * Math.min(1, Math.max(0, m.age / m.life)));
}

export interface RainDrop {
  x: number;
  y: number;
  len: number;
  speed: number;
}

/** a field of rain: fast diagonal streaks, recycled at the bottom */
export function makeRain(rand: () => number, count: number, width: number): RainDrop[] {
  return Array.from({ length: count }, () => ({
    x: rand() * width * 1.2,
    y: rand() * SCENE_HEIGHT,
    len: 16 + rand() * 14,
    speed: 1350 + rand() * 550,
  }));
}

export function stepRain(
  drops: RainDrop[],
  dt: number,
  width: number,
  rand: () => number,
  floor: number = SCENE_HEIGHT,
): void {
  for (const d of drops) {
    d.y += d.speed * dt;
    d.x -= d.speed * 0.18 * dt;
    if (d.y - d.len > floor) {
      d.y = -d.len;
      d.x = rand() * width * 1.2;
    }
    if (d.x < -40) d.x += width + 80;
  }
}

export interface SnowFlake {
  x: number;
  y: number;
  r: number;
  speed: number;
  phase: number;
}

/** slow drifting snow, swaying as it falls */
export function makeSnow(rand: () => number, count: number, width: number): SnowFlake[] {
  return Array.from({ length: count }, () => ({
    x: rand() * width,
    y: rand() * SCENE_HEIGHT,
    r: 1.6 + rand() * 1.9,
    speed: 55 + rand() * 65,
    phase: rand() * Math.PI * 2,
  }));
}

export function stepSnow(flakes: SnowFlake[], dt: number, width: number, rand: () => number): void {
  for (const f of flakes) {
    f.y += f.speed * dt;
    if (f.y > SCENE_HEIGHT + 4) {
      f.y = -4;
      f.x = rand() * width;
    }
  }
}

export interface Dimple {
  /** center as fractions of the scene width / the surface band height */
  fx: number;
  fy: number;
  r: number;
  age: number;
  life: number;
}

/** rain dimples on the sea's surface: small rings that bloom and fade */
export function makeDimples(rand: () => number, count: number): Dimple[] {
  return Array.from({ length: count }, () => ({
    fx: rand(),
    fy: rand(),
    r: 7 + rand() * 11,
    age: rand() * 1.4,
    life: 0.9 + rand() * 0.9,
  }));
}

export function stepDimples(dimples: Dimple[], dt: number, rand: () => number): void {
  for (const d of dimples) {
    d.age += dt;
    if (d.age > d.life) {
      d.fx = rand();
      d.fy = rand();
      d.r = 7 + rand() * 11;
      d.age = 0;
      d.life = 0.9 + rand() * 0.9;
    }
  }
}

export interface Mote {
  x: number;
  y: number;
  r: number;
  speed: number;
  phase: number;
}

/**
 * drifting particulate at one depth: plankton in the water, dust in
 * the starfield. near motes are bigger and fainter, the cheap stand-in
 * for out of focus; far motes are small and dim.
 */
export function makeMotes(
  rand: () => number,
  count: number,
  width: number,
  height: number,
  near: boolean,
): Mote[] {
  return Array.from({ length: count }, () => ({
    x: rand() * width,
    y: rand() * height,
    r: near ? 2.2 + rand() * 2.6 : 0.8 + rand() * 1.1,
    speed: 3 + rand() * 7,
    phase: rand() * Math.PI * 2,
  }));
}

export function stepMotes(motes: Mote[], dt: number, width: number, height: number): void {
  for (const m of motes) {
    m.phase += dt * 0.35;
    m.x += m.speed * dt;
    m.y += Math.cos(m.phase) * dt * 3.5;
    if (m.x > width + 6) m.x = -6;
    if (m.y < -6) m.y = height + 6;
    if (m.y > height + 6) m.y = -6;
  }
}

export interface MistBand {
  x: number;
  y: number;
  rx: number;
  speed: number;
}

/** wind-blown mist: wide soft bands crossing the skyline, wrapped */
export function makeMist(rand: () => number, count: number, width: number): MistBand[] {
  return Array.from({ length: count }, (_, i) => ({
    x: rand() * width,
    y: 540 + ((i * 97) % 340) + rand() * 30,
    rx: 240 + rand() * 160,
    speed: 45 + rand() * 35,
  }));
}

export function stepMist(bands: MistBand[], dt: number, width: number): void {
  for (const b of bands) {
    b.x += b.speed * dt;
    if (b.x - b.rx > width) b.x = -b.rx;
  }
}

/**
 * how much of the star field survives the sky: rain and snow mean
 * cloud cover over the city, so its stars all but vanish behind it.
 * a clear or windy night keeps them, and the voyage rides above
 * weather entirely — only the city's sky ever dims.
 */
export function starDim(weather: SaverWeather | null, sceneId: string | undefined): number {
  if (sceneId !== 'city') return 1;
  return weather === 'rain' || weather === 'snow' ? 0.15 : 1;
}

/** blend two #rrggbb colors, t in [0, 1] */
export function mixHex(a: string, b: string, t: number): string {
  const ch = (hex: string, i: number) => parseInt(hex.slice(i, i + 2), 16);
  const mix = [1, 3, 5].map((i) =>
    Math.round(ch(a, i) + (ch(b, i) - ch(a, i)) * Math.min(1, Math.max(0, t))),
  );
  return `#${mix.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

/**
 * the sky for a local hour: the base palette holds most of the day,
 * with a soft dawn blend around 06:15 and a warm dusk blend around
 * 18:15. scenes without dawn/dusk palettes keep their base sky.
 */
export function skyAt(scene: SceneDef, hour: number): { from: string; to: string } | undefined {
  const base = scene.sky;
  if (!base) return undefined;
  const dawn = scene.skyDawn ?? base;
  const dusk = scene.skyDusk ?? base;
  const keys: [number, { from: string; to: string }][] = [
    [0, base],
    [4.75, base],
    [6.25, dawn],
    [7.75, base],
    [16.5, base],
    [18.25, dusk],
    [19.75, base],
    [24, base],
  ];
  const h = ((hour % 24) + 24) % 24;
  for (let i = 1; i < keys.length; i++) {
    if (h <= keys[i][0]) {
      const [h0, p0] = keys[i - 1];
      const [h1, p1] = keys[i];
      if (p0 === p1) return p0;
      const t = (h - h0) / (h1 - h0);
      return { from: mixHex(p0.from, p1.from, t), to: mixHex(p0.to, p1.to, t) };
    }
  }
  return base;
}

/**
 * the clock's slow wander, in scene units: two long incommensurate
 * sines keep it within a ~12-unit radius of its corner, so no pixel
 * holds the same glyph long enough to burn in, and it never leaves
 * the top-right region.
 */
export function clockDrift(t: number): { dx: number; dy: number } {
  return {
    dx: Math.sin((t * Math.PI * 2) / 233) * 11,
    dy: Math.cos((t * Math.PI * 2) / 311) * 6,
  };
}

/**
 * a swim-bend offset: the traveling wave a fish's body makes, zero at
 * the head and full at the tail, bounded by amp. frac runs head (0)
 * to tail (1) along the art; phase advances with time and the
 * instance's own roll, so no two fish bend together.
 */
export function swimOffset(frac: number, phase: number, amp: number): number {
  const f = Math.min(1, Math.max(0, frac));
  if (f === 0) return 0;
  return Math.sin(phase - f * Math.PI * 2.2) * amp * f;
}

/**
 * a jellyfish's pulse: the contraction (the bell squeezes, the body
 * rises) occupies the first stretch of the cycle, then a long relaxed
 * glide. contract is 0..1 over a cycle position in [0, 1).
 */
export function jellyPulse(cycle: number): { contract: number } {
  const c = ((cycle % 1) + 1) % 1;
  if (c >= 0.55) return { contract: 0 };
  const s = Math.sin((Math.PI * c) / 0.55);
  return { contract: Math.pow(Math.max(0, s), 1.5) };
}

/**
 * how a jelly's tentacles hang at a point in the pulse cycle: they
 * follow the bell with a lag — drawing up and bunching at the
 * contraction, trailing long, loose and free-swinging on the glide.
 * scaleY is the length, scaleX the spread, swayAmp the swing room.
 */
export function tentacleShape(
  cycle: number,
  lag = 0.12,
): { scaleX: number; scaleY: number; swayAmp: number; contract: number } {
  const { contract } = jellyPulse(cycle - lag);
  return {
    contract,
    scaleY: 1.05 - 0.23 * contract,
    scaleX: 1.04 - 0.12 * contract,
    swayAmp: 2.5 + 4.5 * (1 - contract),
  };
}

/**
 * a tentacle's sway at a point down its length: a traveling sine,
 * nothing at the anchor under the bell, fullest at the tips.
 */
export function tentacleSway(frac: number, phase: number, amp: number): number {
  const f = Math.min(1, Math.max(0, frac));
  if (f === 0) return 0;
  return Math.sin(phase - f * Math.PI * 1.6) * amp * f;
}

/** a looming shape's fade over its crossing: gone at the edges, full mid-way */
export function fadeAlpha(progress: number): number {
  const p = Math.min(1, Math.max(0, progress));
  if (p <= 0 || p >= 1) return 0;
  return Math.pow(Math.sin(Math.PI * p), 0.7);
}

/** a paddle wobble: a small roll that follows the distance travelled */
export function wobbleAngle(distance: number, phase: number, amp: number): number {
  return Math.sin(distance * 0.045 + phase) * amp;
}

/** a gliding ray's flap: its scaleY breathing around 1 */
export function flapScale(t: number, phase: number, amp: number): number {
  return 1 + Math.sin(t * 1.15 + phase) * 0.22 * amp;
}

/** a satellite's blink: mostly dark, with a short bright pulse */
export function blinkAlpha(t: number, phase: number): number {
  return Math.sin(t * 2.4 + phase) > 0.72 ? 1 : 0.07;
}

/**
 * a darting resident's offset from home over one behaviour cycle, in
 * units of its dart range: hover by home, a quick burst out, a hover
 * there, and the swim back. dir picks the side; the caller alternates
 * it cycle by cycle.
 */
export function dartOffset(localT: number, period: number, dir: 1 | -1): number {
  const t = (((localT % period) + period) % period) as number;
  const ease = (u: number) => 1 - Math.pow(1 - u, 3);
  let m: number;
  if (t < 2.6) m = Math.sin(t * 2.1) * 0.06;
  else if (t < 3.05) m = ease((t - 2.6) / 0.45);
  else if (t < 4.4) m = 1 + Math.sin((t - 3.05) * 2.4) * 0.05;
  else if (t < 5.0) m = 1 - ease((t - 4.4) / 0.6);
  else m = Math.sin(t * 2.1) * 0.06;
  return m * dir;
}

export interface FireworkSpark {
  x: number;
  y: number;
  vx: number;
  vy: number;
  age: number;
  life: number;
  color: string;
}

export interface Firework {
  x: number;
  y: number;
  vy: number;
  apex: number;
  burst: boolean;
  sparks: FireworkSpark[];
}

export const FIREWORK_COLORS = ['#ff5d5d', '#ffd166', '#7bf1a8', '#6ec3ff', '#e39ff6'];

/** a firework rocket, launched from the street toward its apex */
export function spawnFirework(rand: () => number, sceneW: number): Firework {
  return {
    x: sceneW * (0.12 + rand() * 0.76),
    y: SCENE_HEIGHT,
    vy: -(620 + rand() * 260),
    apex: SCENE_HEIGHT * (0.16 + rand() * 0.3),
    burst: false,
    sparks: [],
  };
}

/** advance a firework; null once every spark has burned out */
export function stepFirework(fw: Firework, dt: number, rand: () => number): Firework | null {
  if (!fw.burst) {
    const y = fw.y + fw.vy * dt;
    if (y > fw.apex) return { ...fw, y };
    const color =
      FIREWORK_COLORS[Math.floor(rand() * FIREWORK_COLORS.length) % FIREWORK_COLORS.length];
    const sparks: FireworkSpark[] = [];
    const n = 26;
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + rand() * 0.3;
      const sp = 130 + rand() * 190;
      sparks.push({
        x: fw.x,
        y: fw.apex,
        vx: Math.cos(a) * sp,
        vy: Math.sin(a) * sp,
        age: 0,
        life: 1.1 + rand() * 0.7,
        color,
      });
    }
    return { ...fw, y: fw.apex, burst: true, sparks };
  }
  const sparks = fw.sparks.map((s) => ({
    ...s,
    age: s.age + dt,
    x: s.x + s.vx * dt,
    y: s.y + s.vy * dt,
    vy: s.vy + 300 * dt,
    vx: s.vx * (1 - 0.6 * dt),
  }));
  if (sparks.every((s) => s.age >= s.life)) return null;
  return { ...fw, sparks };
}

/** a #rrggbb color at an alpha, for gradient stops */
function rgba(hex: string, alpha: number): string {
  const ch = (i: number) => parseInt(hex.slice(i, i + 2), 16);
  return `rgba(${ch(1)}, ${ch(3)}, ${ch(5)}, ${alpha})`;
}

interface Star {
  x: number;
  y: number;
  phase: number;
  base: number;
}

/** one look of a sprite: its art with the tint baked in, plus the
 *  underside and ring split that belong to that art */
interface SpriteArt {
  img: HTMLImageElement | HTMLCanvasElement;
  /** the tentacle sprite under a jellyfish's bell, when the def has one */
  underImg: HTMLImageElement | HTMLCanvasElement | null;
  /** composite height over width for a sprite with an underside */
  aspect: number | null;
  /** a ringed planet's art, split into disc, ring and front arc */
  ringParts: RingParts | null;
}

interface SpriteRun {
  def: SceneSprite;
  img: HTMLImageElement | HTMLCanvasElement;
  /** center in scene units; before the first step it is a width fraction */
  x: number;
  placed: boolean;
  speed: number;
  phase: number;
  /** per-instance variety from the def's variance; 1 is the plain def */
  scaleMul: number;
  opacityMul: number;
  /** a ringed planet's art, split into disc, ring and front arc */
  ringParts: RingParts | null;
  /** rare visitors wait off-stage; everything else is always active */
  active: boolean;
  /** seconds until a waiting visitor's next crossing */
  wait: number;
  /** the tentacle sprite under a jellyfish's bell, when the def has one */
  underImg: HTMLImageElement | HTMLCanvasElement | null;
  /** composite height over width for a sprite with an underside */
  aspect: number | null;
  /** every look this sprite owns, built the way the worn one was; a
   *  rare visitor rolls a fresh look for each visit, so an extra art
   *  file in its list is seen on stage, not just loaded */
  arts: SpriteArt[];
  /** vertical scatter rolled from the def's yJitter, in scene units */
  yOff: number;
  /** distance travelled, for the motion-synced paddle wobble */
  dist: number;
  /** a hovering visitor's pause: seconds left, and whether it paused yet */
  hoverLeft: number;
  hovered: boolean;
  /** a darting resident's current offset from its home, in scene units */
  dartX: number;
  /** behaviour state: a mode timer and the current mode (the tang's ride) */
  modeT: number;
  mode: number;
  /** facing for behaviour sprites, whose travel isn't their def's speed */
  faceFlip: boolean;
}

interface LayerRun {
  def: SceneLayer;
  img: HTMLCanvasElement | HTMLImageElement;
  w: number;
  h: number;
  offset: number;
  /** the art cycle: the base image, then any variants, each sized */
  tiles: { img: HTMLCanvasElement | HTMLImageElement; w: number }[];
}

interface Bubble {
  /** emitter position as a fraction of the scene width */
  fx: number;
  /** height above the bottom, in scene units */
  by: number;
  r: number;
  speed: number;
  phase: number;
}

/** mix an image toward a color on an offscreen canvas (atmospheric depth) */
/** natural size of a sprite image; a tinted canvas only knows its own */
function natSize(img: HTMLImageElement | HTMLCanvasElement): { w: number; h: number } {
  const im = img as HTMLImageElement;
  return { w: im.naturalWidth || img.width, h: im.naturalHeight || img.height };
}

function tinted(img: HTMLImageElement, color: string, amount: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = img.naturalWidth || img.width;
  c.height = img.naturalHeight || img.height;
  const ctx = c.getContext('2d');
  if (!ctx) return c;
  ctx.drawImage(img, 0, 0);
  ctx.globalCompositeOperation = 'source-atop';
  ctx.globalAlpha = amount;
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, c.width, c.height);
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'source-over';
  return c;
}

/**
 * the ringed planet's geometry inside planet.png, as fractions of the
 * art's own size, measured off the art: where the disc sits, where the
 * ring pivots, and the ring's tilt in radians. the art bakes the ring
 * in behind the disc, so the engine splits the two apart and re-lays
 * the ring's near arc over the disc's face.
 */
const PLANET_ART = {
  discCx: 0.5055,
  discCy: 0.499,
  discRx: 0.2804,
  discRy: 0.2975,
  ringCx: 0.4994,
  ringCy: 0.5003,
  ringTilt: 0.757,
  /** the ring band's outer and inner ellipses, fitted to the art */
  ringAOut: 0.6184,
  ringBOut: 0.3336,
  ringAIn: 0.4644,
  ringBIn: 0.2382,
};

interface RingParts {
  disc: HTMLCanvasElement;
  ring: HTMLCanvasElement;
  /** the ring band redrawn whole, for the arc that crosses the disc */
  front: HTMLCanvasElement;
  /** the same band in shadow ink: the ring's shade across the disc */
  shadow: HTMLCanvasElement;
}

/** split planet.png into its disc, its (softened) ring, and the band */
export function splitRingedPlanet(img: HTMLImageElement): RingParts {
  const w = img.naturalWidth || img.width;
  const h = img.naturalHeight || img.height;
  if (!w || !h) {
    // art that decoded to nothing: getImageData on a zero-size canvas
    // throws, so hand back blank parts and let the sprite draw nothing
    const blank = () => {
      const c = document.createElement('canvas');
      c.width = 1;
      c.height = 1;
      return c;
    };
    return { disc: blank(), ring: blank(), front: blank(), shadow: blank() };
  }
  const cx = PLANET_ART.discCx * w;
  const cy = PLANET_ART.discCy * h;
  const rx = PLANET_ART.discRx * w;
  const ry = PLANET_ART.discRy * h;
  const disc = document.createElement('canvas');
  disc.width = w;
  disc.height = h;
  const dctx = disc.getContext('2d');
  if (dctx) {
    dctx.beginPath();
    dctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    dctx.clip();
    dctx.drawImage(img, 0, 0);
  }
  const ring = document.createElement('canvas');
  ring.width = w;
  ring.height = h;
  const rctx = ring.getContext('2d');
  let bandColor = '#ded3f2';
  if (rctx) {
    rctx.drawImage(img, 0, 0);
    // cut the disc out a hair small; the disc pass paints over the seam
    rctx.globalCompositeOperation = 'destination-out';
    rctx.beginPath();
    rctx.ellipse(cx, cy, rx * 0.995, ry * 0.995, 0, 0, Math.PI * 2);
    rctx.fill();
    // soften the art's flat white ring toward pale lavender
    rctx.globalCompositeOperation = 'source-atop';
    rctx.globalAlpha = 0.35;
    rctx.fillStyle = '#b3a1e6';
    rctx.fillRect(0, 0, w, h);
    rctx.globalAlpha = 1;
    rctx.globalCompositeOperation = 'source-over';
    // the band the front arc is drawn from wears the ring's own color
    const data = rctx.getImageData(0, 0, w, h).data;
    let rSum = 0;
    let gSum = 0;
    let bSum = 0;
    let n = 0;
    for (let i = 0; i < data.length; i += 997 * 4) {
      if (data[i + 3] > 128) {
        rSum += data[i];
        gSum += data[i + 1];
        bSum += data[i + 2];
        n++;
      }
    }
    if (n) {
      bandColor = `rgb(${Math.round(rSum / n)}, ${Math.round(gSum / n)}, ${Math.round(bSum / n)})`;
    }
  }
  // the stretch of band that crosses the disc's face is hidden behind
  // the disc in the art, so it is redrawn from the fitted ellipses
  const front = document.createElement('canvas');
  front.width = w;
  front.height = h;
  const fctx = front.getContext('2d');
  if (fctx) {
    fctx.fillStyle = bandColor;
    fctx.beginPath();
    fctx.ellipse(
      PLANET_ART.ringCx * w,
      PLANET_ART.ringCy * h,
      PLANET_ART.ringAOut * w,
      PLANET_ART.ringBOut * h,
      PLANET_ART.ringTilt,
      0,
      Math.PI * 2,
    );
    fctx.ellipse(
      PLANET_ART.ringCx * w,
      PLANET_ART.ringCy * h,
      PLANET_ART.ringAIn * w,
      PLANET_ART.ringBIn * h,
      PLANET_ART.ringTilt,
      0,
      Math.PI * 2,
    );
    fctx.fill('evenodd');
  }
  // the shadow twin of the band: the same fitted ellipses in dark ink,
  // drawn under the front arc so the ring shades the disc it crosses
  const shadow = document.createElement('canvas');
  shadow.width = w;
  shadow.height = h;
  const sctx = shadow.getContext('2d');
  if (sctx) {
    sctx.fillStyle = '#100826';
    sctx.beginPath();
    sctx.ellipse(
      PLANET_ART.ringCx * w,
      PLANET_ART.ringCy * h,
      PLANET_ART.ringAOut * w,
      PLANET_ART.ringBOut * h,
      PLANET_ART.ringTilt,
      0,
      Math.PI * 2,
    );
    sctx.ellipse(
      PLANET_ART.ringCx * w,
      PLANET_ART.ringCy * h,
      PLANET_ART.ringAIn * w,
      PLANET_ART.ringBIn * h,
      PLANET_ART.ringTilt,
      0,
      Math.PI * 2,
    );
    sctx.fill('evenodd');
  }
  return { disc, ring, front, shadow };
}

const DPR_CAP = 1.5;

export class SceneRenderer {
  private ctx: CanvasRenderingContext2D | null;
  private raf = 0;
  private last = 0;
  private time = 0;
  private running = false;
  private scene: SceneDef | null = null;
  private layers: LayerRun[] = [];
  private sprites: SpriteRun[] = [];
  private stars: { def: NonNullable<SceneDef['stars']>[number]; stars: Star[]; offset: number }[] =
    [];
  private rand: () => number = seededRandom(1);
  private bubbles: Bubble[] = [];
  private meteor: Meteor | null = null;
  private meteorWait = 8;
  private weather: SaverWeather | null = null;
  private holiday: HolidayId | null = null;
  private rain: RainDrop[] = [];
  private snow: SnowFlake[] = [];
  private snowCount = 0;
  private motesFar: Mote[] = [];
  private motesNear: Mote[] = [];
  private dimples: Dimple[] = [];
  private mist: MistBand[] = [];
  private fireworks: Firework[] = [];
  private fireworkWait = 2;
  private onVisibility = () => {
    if (document.hidden) this.pause();
    else if (this.running) this.resume();
  };

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext('2d');
  }

  setScene(scene: SceneDef, images: Map<string, HTMLImageElement>, seed = 7) {
    this.scene = scene;
    const rand = seededRandom(seed * 1000 + scene.id.length * 131);
    this.rand = rand;
    this.layers = scene.layers.flatMap((def) => {
      const img = images.get(def.image);
      if (!img) return [];
      const { w, h } = layerSize(img, def.height);
      const drawn = def.tint && def.tintAmount ? tinted(img, def.tint, def.tintAmount) : img;
      const tiles = [{ img: drawn, w }];
      for (const v of def.variants ?? []) {
        const vimg = images.get(v);
        if (!vimg) continue;
        tiles.push({
          img: def.tint && def.tintAmount ? tinted(vimg, def.tint, def.tintAmount) : vimg,
          w: layerSize(vimg, def.height).w,
        });
      }
      return [{ def, img: drawn, w, h, offset: rand() * w, tiles }];
    });
    // a sprite that only visits on a holiday sits the rest of the
    // year out entirely: it is not in this scene's cast at all
    const cast = scene.sprites.filter((def) => !def.holiday || def.holiday === this.holiday);
    let heroOrdinal = 0;
    this.sprites = cast.flatMap((def) => {
      // per-instance variety: the art and the tint cycle by instance,
      // so a lane of traffic or a school is a mix, not clones
      const artCycle = [def.image, ...(def.images ?? [])];
      const underCycle = [def.underside, ...(def.undersides ?? [])];
      const runs: SpriteRun[] = [];
      for (let i = 0; i < Math.max(1, def.count); i++) {
        // a creature's depth tint bakes into its art — the def's own
        // tint, or the palette entry for this instance; the ringed
        // planet keeps its raw art, its split passes work in its colors
        const tintColor = def.tints?.length ? def.tints[i % def.tints.length] : def.tint;
        // one look of this instance: the art at cycle place k, tint
        // baked, with the underside and ring split that belong to it
        const buildArt = (k: number): SpriteArt | null => {
          const img = images.get(artCycle[k % artCycle.length]);
          if (!img) return null;
          const drawn =
            tintColor && def.tintAmount && !def.ring ? tinted(img, tintColor, def.tintAmount) : img;
          const underFile = underCycle[k % underCycle.length];
          const underImg = underFile ? (images.get(underFile) ?? null) : null;
          let aspect: number | null = null;
          if (underImg) {
            const natW = img.naturalWidth || img.width;
            const bellH = img.naturalHeight || img.height;
            const tentH = underImg.naturalHeight || underImg.height;
            const shared = (def.undersideOverlap ?? 0) * tentH;
            if (natW > 0) aspect = (bellH + tentH - shared) / natW;
          }
          return {
            img: drawn,
            underImg,
            aspect,
            ringParts: def.ring ? splitRingedPlanet(img) : null,
          };
        };
        const own = buildArt(i);
        if (!own) continue;
        const hero = def.spawnEveryMax !== undefined;
        // a visitor comes back again and again, so it keeps every look
        // it owns and rolls a fresh one for each visit (see the exit in
        // step); everyone else wears the one look its place names
        let arts = [own];
        if (hero && artCycle.length > 1) {
          arts = artCycle
            .map((_, k) => (k === i % artCycle.length ? own : buildArt(k)))
            .filter((a): a is SpriteArt => a !== null);
        }
        const run: SpriteRun = {
          def,
          img: own.img,
          // a lone placed sprite starts where the manifest puts it; the
          // rest spread across the width and a little beyond it
          x: def.x !== undefined && def.count === 1 ? def.x : rand() * 1.3 - 0.15,
          placed: false,
          speed: def.speed * (0.75 + rand() * 0.5),
          phase: rand() * Math.PI * 2 + i,
          scaleMul: 1,
          opacityMul: 1,
          ringParts: own.ringParts,
          active: !hero,
          wait: 0,
          underImg: own.underImg,
          aspect: own.aspect,
          arts,
          yOff: def.yJitter ? (rand() * 2 - 1) * def.yJitter * SCENE_HEIGHT : 0,
          dist: 0,
          hoverLeft: 0,
          hovered: false,
          dartX: 0,
          modeT: 6 + rand() * 10,
          mode: 0,
          faceFlip: false,
        };
        if (hero) {
          // the first visit comes soon after the scene opens, and the
          // cast's visitors stagger by their place in it, so a scene
          // with many of them doesn't open with all of them at once;
          // later visits roll the manifest's full wait
          run.active = false;
          run.placed = true;
          run.x = -9999;
          run.wait = 4 + rand() * 14 + heroOrdinal * 25;
          heroOrdinal++;
        }
        if (def.variance) {
          // one seeded roll per instance: scale spreads over 0.7–1.15
          // and the small end of the range draws fainter, like depth
          const t = rand();
          run.scaleMul = 1 + def.variance * (t * 0.45 - 0.3);
          run.opacityMul = 1 - def.variance * (1 - t) * 0.35;
        }
        runs.push(run);
      }
      return runs;
    });
    this.bubbles = scene.bubbles
      ? Array.from({ length: 26 }, (_, i) => this.newBubble(rand, i, true))
      : [];
    this.meteor = null;
    this.meteorWait = 6 + rand() * 10;
    this.fireworks = [];
    this.fireworkWait = 1.5 + rand() * 3;
    // weather set before the scene still lands on it
    if (this.weather) this.setWeather(this.weather);
    else this.rebuildPrecip();
    this.stars = (scene.stars ?? []).map((def) => ({
      def,
      offset: 0,
      stars: Array.from({ length: def.count }, () => ({
        x: rand(),
        y: rand() * 0.85,
        phase: rand() * Math.PI * 2,
        base: 0.65 + rand() * 0.35,
      })),
    }));
    if (scene.starBand) {
      // gather just over half the field into a diagonal river of
      // stars, the milky way crossing the frame corner to corner
      for (const g of this.stars) {
        for (const s of g.stars) {
          if (rand() < 0.55) {
            const spread = (rand() + rand() + rand()) / 3 - 0.5;
            s.y = Math.min(0.85, Math.max(0, 0.1 + 0.45 * s.x + spread * 0.24));
          }
        }
      }
    }
    this.motesFar = scene.motes ? makeMotes(rand, 70, this.sceneWidth(), SCENE_HEIGHT, false) : [];
    this.motesNear = scene.motes ? makeMotes(rand, 26, this.sceneWidth(), SCENE_HEIGHT, true) : [];
    this.time = 0;
  }

  /**
   * the sky outside, from the server's weather setup (or null when it
   * isn't set up): rebuilds the particle fields for the current scene.
   * the voyage is space — weather never touches it.
   */
  setWeather(mode: SaverWeather | null) {
    this.weather = mode;
    const id = this.scene?.id;
    const width = this.sceneWidth();
    this.rain =
      mode === 'rain' && (id === 'city' || id === 'sea')
        ? makeRain(this.rand, id === 'city' ? 110 : 70, width)
        : [];
    this.dimples = mode === 'rain' && id === 'sea' ? makeDimples(this.rand, 26) : [];
    this.mist = mode === 'wind' && id === 'city' ? makeMist(this.rand, 5, width) : [];
    this.rebuildPrecip();
  }

  /**
   * the season outside, from the local date: christmas brings its
   * own snowfall to the city, halloween its moon and bats, the
   * fireworks nights their show. set before the scene lands, and the
   * scene's cast is filtered by it.
   */
  setHoliday(h: HolidayId | null) {
    this.holiday = h;
    this.rebuildPrecip();
  }

  /**
   * snowfall over the city, from the weather or the season, whichever
   * falls harder: the two never stack into a blizzard, and neither
   * cancels the other out.
   */
  private rebuildPrecip() {
    const id = this.scene?.id;
    const weatherCount = this.weather === 'snow' && id === 'city' ? 90 : 0;
    const holidayCount = this.holiday === 'christmas' && id === 'city' ? 55 : 0;
    const count = Math.max(weatherCount, holidayCount);
    if (count === this.snowCount) return;
    this.snowCount = count;
    this.snow = count ? makeSnow(this.rand, count, this.sceneWidth()) : [];
  }

  /** canvas pixels for the current box, capped so big TVs stay smooth */
  resize() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, DPR_CAP);
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
  }

  start() {
    this.running = true;
    document.addEventListener('visibilitychange', this.onVisibility);
    this.resume();
  }

  private loop = (now: number) => {
    if (!this.running) return;
    const dt = Math.min(0.05, (now - this.last) / 1000);
    this.last = now;
    this.step(dt);
    this.draw();
    this.raf = requestAnimationFrame(this.loop);
  };

  /** one still frame, for reduced motion */
  renderStill() {
    this.step(0);
    this.draw();
  }

  stop() {
    this.running = false;
    cancelAnimationFrame(this.raf);
    document.removeEventListener('visibilitychange', this.onVisibility);
  }

  private pause() {
    cancelAnimationFrame(this.raf);
  }

  private resume() {
    if (!this.scene) return;
    cancelAnimationFrame(this.raf);
    this.last = performance.now();
    this.raf = requestAnimationFrame(this.loop);
  }

  /** a bubble off one of the reef's emitter points */
  private newBubble(rand: () => number, i: number, scatter: boolean): Bubble {
    const emitters = [0.08, 0.3, 0.55, 0.78, 0.93];
    return {
      fx: emitters[i % emitters.length] + (rand() - 0.5) * 0.03,
      by: scatter ? rand() * SCENE_HEIGHT * 0.9 : rand() * 30,
      r: 2.2 + rand() * 2.6,
      speed: 26 + rand() * 36,
      phase: rand() * Math.PI * 2,
    };
  }

  private step(dt: number) {
    this.time += dt;
    const sceneW = this.sceneWidth();
    for (const l of this.layers) l.offset += l.def.speed * dt;
    for (const g of this.stars) g.offset += g.def.speed * dt;
    for (const sp of this.sprites) {
      const { w } = spriteSize(sp.img, sp.def.width * sp.scaleMul);
      if (sp.def.spawnEveryMax !== undefined) {
        // a rare visitor: the next wait starts counting down the
        // moment it spawns, alongside the crossing, so the period
        // between visits is the wait or the crossing, whichever is
        // longer — not the two added together
        sp.wait -= dt;
        if (!sp.active) {
          if (sp.wait <= 0 && dt > 0) {
            sp.active = true;
            sp.hovered = false;
            sp.hoverLeft = 0;
            sp.x = sp.speed >= 0 ? -w / 2 : sceneW + w / 2;
            sp.wait = nextSpawnWait(this.rand, sp.def.spawnEveryMin ?? 60, sp.def.spawnEveryMax);
          }
          continue;
        }
        // a visitor that hovers holds its place mid-crossing while
        // its pause runs down (the ufo, sizing up the street)
        if (sp.hoverLeft > 0) {
          sp.hoverLeft -= dt;
          continue;
        }
        sp.x += sp.speed * dt;
        sp.dist += Math.abs(sp.speed * dt);
        if (sp.def.hover && !sp.hovered && dt > 0) {
          const mid = sceneW / 2;
          if (sp.speed > 0 ? sp.x >= mid : sp.x <= mid) {
            sp.hovered = true;
            sp.hoverLeft = sp.def.hover;
          }
        }
        if (heroExited(sp.x, w, sceneW, sp.speed)) {
          sp.active = false;
          // a visitor with more than one look rolls the next one now,
          // while it is off-stage, so the new art is what its next
          // visit is measured and drawn with from the first frame
          if (sp.arts.length > 1) {
            const art = sp.arts[Math.floor(this.rand() * sp.arts.length)];
            sp.img = art.img;
            sp.underImg = art.underImg;
            sp.aspect = art.aspect;
            sp.ringParts = art.ringParts;
          }
        }
        continue;
      }
      if (!sp.placed) {
        sp.x *= sceneW;
        sp.placed = true;
      }
      // a tang riding with the school is driven by the school, below
      if (sp.def.behavior === 'school' && sp.mode === 1) continue;
      // convoy sprites advance raw; their spacing is settled below
      if (sp.def.minGap) {
        sp.x += sp.speed * dt;
        sp.dist += Math.abs(sp.speed * dt);
        continue;
      }
      // a windy sea is a hurried sea: the fish swim a touch faster
      const hurry = this.weather === 'wind' && this.scene?.id === 'sea' ? sp.speed * 1.2 : sp.speed;
      sp.x = spriteStep(sp.x, hurry, dt, w, sceneW);
      sp.dist += Math.abs(hurry * dt);
    }
    // residents: the clownfish darts out from its anemone and back,
    // and the tang cruises, falls in with the school for a while,
    // then peels off again
    for (const sp of this.sprites) {
      if (sp.def.behavior === 'dart') {
        const period = 6.5;
        const local = this.time + sp.phase * 10;
        const cycle = Math.floor(local / period);
        const dir = cycle % 2 === 0 ? 1 : -1;
        const next = dartOffset(local, period, dir as 1 | -1) * (sp.def.dartRange ?? 80);
        if (next !== sp.dartX) sp.faceFlip = next > sp.dartX;
        sp.dartX = next;
      } else if (sp.def.behavior === 'school') {
        sp.modeT -= dt;
        const school = this.sprites.find((r) => r.def.image === 'fish-school.png');
        if (sp.modeT <= 0 && dt > 0) {
          if (sp.mode === 1) {
            sp.mode = 0;
            sp.modeT = 16 + this.rand() * 12;
          } else if (school && Math.abs(school.x - sp.x) < sceneW * 0.45) {
            // the school is near enough to fall in with; joining from
            // across the sea would be a visible teleport
            sp.mode = 1;
            sp.modeT = 9 + this.rand() * 7;
          } else {
            sp.modeT = 5;
          }
        }
        if (sp.mode === 1 && school) {
          // hold a station just behind the school, at its depth
          sp.x = school.x - Math.sign(school.speed || 1) * 150;
          const target = typeof sp.def.y === 'number' ? (0.34 - sp.def.y) * SCENE_HEIGHT : sp.yOff;
          sp.yOff += (target - sp.yOff) * Math.min(1, dt * 1.5);
          sp.faceFlip = school.speed > 0;
        } else {
          sp.yOff += (0 - sp.yOff) * Math.min(1, dt * 1.5);
          sp.faceFlip = sp.speed > 0;
        }
      }
    }
    // convoys: same-def instances keep their gap, lane by lane
    const convoys = new Map<SceneSprite, SpriteRun[]>();
    for (const sp of this.sprites) {
      if (!sp.def.minGap || sp.def.spawnEveryMax !== undefined) continue;
      const group = convoys.get(sp.def);
      if (group) group.push(sp);
      else convoys.set(sp.def, [sp]);
    }
    for (const [def, group] of convoys) {
      // even a group of one goes through enforceGap: it hands back
      // positions normalized onto the track, which is the convoy wrap
      const { w } = spriteSize(group[0].img, def.width * group[0].scaleMul);
      const xs = enforceGap(
        group.map((r) => r.x),
        w,
        sceneW,
        def.minGap ?? 0,
        def.speed >= 0 ? 1 : -1,
      );
      group.forEach((r, i) => {
        r.x = xs[i];
      });
    }
    for (let i = 0; i < this.bubbles.length; i++) {
      const b = this.bubbles[i];
      b.by += b.speed * dt;
      if (b.by > SCENE_HEIGHT * 0.94) this.bubbles[i] = this.newBubble(this.rand, i, false);
    }
    if (this.scene?.shootingStars) {
      if (this.meteor) {
        this.meteor = stepMeteor(this.meteor, dt);
      } else if (dt > 0) {
        this.meteorWait -= dt;
        if (this.meteorWait <= 0) {
          this.meteor = spawnMeteor(this.rand, sceneW);
          this.meteorWait = 20 + this.rand() * 25;
        }
      }
    }
    // fireworks on their nights over the city — but never in the
    // rain, which grounds the show entirely
    if (this.holiday === 'fireworks' && this.scene?.id === 'city' && this.weather !== 'rain') {
      this.fireworks = this.fireworks
        .map((fw) => stepFirework(fw, dt, this.rand))
        .filter((fw): fw is Firework => fw !== null);
      if (dt > 0) {
        this.fireworkWait -= dt;
        if (this.fireworkWait <= 0) {
          this.fireworks.push(spawnFirework(this.rand, sceneW));
          this.fireworkWait = 8 + this.rand() * 12;
        }
      }
    } else if (this.fireworks.length) {
      this.fireworks = [];
    }
    // the weather's particles ride the same clock, so they pause with
    // everything else when the tab hides
    if (this.rain.length) {
      const floor = this.scene?.id === 'sea' ? SCENE_HEIGHT * 0.5 : SCENE_HEIGHT;
      stepRain(this.rain, dt, sceneW, this.rand, floor);
    }
    if (this.snow.length) stepSnow(this.snow, dt, sceneW, this.rand);
    if (this.dimples.length) stepDimples(this.dimples, dt, this.rand);
    if (this.motesFar.length) stepMotes(this.motesFar, dt, sceneW, SCENE_HEIGHT);
    if (this.motesNear.length) stepMotes(this.motesNear, dt, sceneW, SCENE_HEIGHT);
    if (this.mist.length) stepMist(this.mist, dt, sceneW);
  }

  private sceneWidth(): number {
    if (!this.canvas.height) return 1920;
    return (this.canvas.width / this.canvas.height) * SCENE_HEIGHT;
  }

  private draw() {
    const ctx = this.ctx;
    const scene = this.scene;
    if (!ctx || !scene || !this.canvas.width) return;
    const W = this.canvas.width;
    const H = this.canvas.height;
    const scale = H / SCENE_HEIGHT;
    const sceneW = W / scale;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);

    ctx.globalAlpha = 1;
    ctx.fillStyle = scene.background;
    ctx.fillRect(0, 0, sceneW, SCENE_HEIGHT);
    const now = new Date();
    let sky = skyAt(scene, now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600);
    // rain greys the city's sky a step toward slate, whatever the hour
    if (sky && scene.id === 'city' && this.weather === 'rain') {
      sky = {
        from: mixHex(sky.from, '#3d4454', 0.35),
        to: mixHex(sky.to, '#59616f', 0.35),
      };
    }
    if (sky) {
      const g = ctx.createLinearGradient(0, 0, 0, SCENE_HEIGHT);
      g.addColorStop(0, sky.from);
      g.addColorStop(1, sky.to);
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, sceneW, SCENE_HEIGHT);
    }

    this.drawStars(ctx, sceneW);
    if (scene.moon) this.drawMoon(ctx, sceneW);
    if (this.meteor) this.drawMeteor(ctx);
    if (scene.rays) this.drawRays(ctx, sceneW);
    if (scene.shimmer) this.drawShimmer(ctx, sceneW);

    // layers in manifest order, far first; every ground layer shares
    // the one bottom baseline so only the tops stagger. after each
    // layer come its fog bands and the sprites that live at its depth
    for (let i = 0; i < this.layers.length; i++) {
      this.drawLayer(ctx, this.layers[i], sceneW);
      for (const fog of scene.fog ?? []) {
        if (fog.after === i) this.drawFog(ctx, fog, sceneW);
      }
      for (const sp of this.sprites) {
        if (sp.def.layer === i) this.drawSprite(ctx, sp);
      }
      // the far particulate hangs behind everything but the back plane
      if (i === 0 && this.motesFar.length) this.drawMotes(ctx, this.motesFar, false);
    }
    ctx.globalAlpha = 1;

    // weather that lives in the air and on the street sits at layer
    // depth: wind mist over the skyline, rain sheen on the street
    if (this.mist.length) this.drawMist(ctx);
    if (scene.id === 'city' && this.weather === 'rain') this.drawStreetSheen(ctx, sceneW);

    // the season's dressing on the city: christmas lights strung
    // along the street, a pumpkin-lit window cluster at halloween
    if (scene.id === 'city' && this.holiday === 'christmas') this.drawStringLights(ctx, sceneW);
    if (scene.id === 'city' && this.holiday === 'halloween') this.drawPumpkinWindows(ctx, sceneW);
    // and at halloween the sea itself goes a little green and sickly
    if (scene.id === 'sea' && this.holiday === 'halloween') {
      ctx.fillStyle = 'rgba(24, 90, 44, 0.10)';
      ctx.fillRect(0, 0, sceneW, SCENE_HEIGHT);
    }

    if (scene.caustics) this.drawCaustics(ctx, sceneW);
    if (this.bubbles.length) this.drawBubbles(ctx, sceneW);
    for (const sp of this.sprites) {
      if (sp.def.layer === undefined || sp.def.layer >= this.layers.length) {
        this.drawSprite(ctx, sp);
      }
    }
    // the near particulate drifts in front of the cast, out of focus
    if (this.motesNear.length) this.drawMotes(ctx, this.motesNear, true);
    // precipitation falls in front of everything but the clock
    if (this.rain.length) this.drawRain(ctx);
    if (this.dimples.length) this.drawDimples(ctx, sceneW);
    if (this.snow.length) this.drawSnow(ctx);
    if (this.fireworks.length) this.drawFireworks(ctx);
    if (scene.clock) this.drawClock(ctx, sceneW);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
  }

  /**
   * one layer's tiles across the scene. a plain strip mirror-tiles, so
   * a tile's right edge always meets the next tile's right edge: no
   * seam, whatever the art's edges do. a strip with variants cycles
   * its art instead, trading the mirror's symmetry for variety.
   */
  private drawLayer(ctx: CanvasRenderingContext2D, l: LayerRun, sceneW: number) {
    const y = l.def.anchor === 'top' ? 0 : SCENE_HEIGHT - l.h;
    ctx.globalAlpha = l.def.opacity ?? 1;
    const placements: { x: number; flip: boolean; w: number }[] = [];
    if (l.tiles.length > 1) {
      for (const p of variantTiles(
        l.offset,
        l.tiles.map((t) => t.w),
        sceneW,
      )) {
        const t = l.tiles[p.index];
        ctx.drawImage(t.img, p.x, y, t.w, l.h);
        placements.push({ x: p.x, flip: false, w: t.w });
      }
    } else {
      for (const t of mirrorTiles(-l.offset, l.w, sceneW)) {
        if (!t.flip) {
          ctx.drawImage(l.img, t.x, y, l.w, l.h);
        } else {
          ctx.save();
          ctx.translate(t.x + l.w, y);
          ctx.scale(-1, 1);
          ctx.drawImage(l.img, 0, 0, l.w, l.h);
          ctx.restore();
        }
        placements.push({ x: t.x, flip: t.flip, w: l.w });
      }
    }
    if (l.def.glow) this.drawGlow(ctx, l, y, placements);
    if (l.def.twinkle) this.drawLayerTwinkle(ctx, l, y, placements);
    ctx.globalAlpha = 1;
  }

  /** tiny lights along a distant strip, twinkling out of sync */
  private drawLayerTwinkle(
    ctx: CanvasRenderingContext2D,
    l: LayerRun,
    y: number,
    placements: { x: number; flip: boolean; w: number }[],
  ) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const p of placements) {
      // a stable per-tile seed: the same lights in the same places
      // every frame, only their brightness breathes; the tile index
      // comes from its scroll position, so the lights ride the strip
      const k = Math.round((p.x + l.offset) / Math.max(1, p.w));
      const rand = seededRandom(k * 7919 + 17);
      for (let i = 0; i < 22; i++) {
        const fx = rand();
        const fy = 0.3 + rand() * 0.66;
        const phase = rand() * Math.PI * 2;
        const warm = rand() > 0.35;
        const tw = 0.5 + 0.5 * Math.sin(this.time * 1.4 + phase);
        const gx = p.flip ? p.x + (1 - fx) * p.w : p.x + fx * p.w;
        ctx.globalAlpha = 0.12 + 0.3 * tw * tw;
        ctx.fillStyle = warm ? '#ffd9a0' : '#eaf2ff';
        ctx.beginPath();
        ctx.arc(gx, y + fy * l.h, 1.6, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /** the pools of light under a layer's lamps, one per tile placement */
  private drawGlow(
    ctx: CanvasRenderingContext2D,
    l: LayerRun,
    y: number,
    placements: { x: number; flip: boolean; w: number }[],
  ) {
    const glow = l.def.glow;
    if (!glow) return;
    const gy = y + glow.y * l.h;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const p of placements) {
      for (const f of glow.points) {
        // a mirrored tile's lamps sit at the mirrored fractions
        const gx = p.flip ? p.x + (1 - f) * p.w : p.x + f * p.w;
        ctx.save();
        ctx.translate(gx, gy);
        ctx.scale(1, 0.42);
        const g = ctx.createRadialGradient(0, 0, 0, 0, 0, glow.radius);
        g.addColorStop(0, rgba(glow.color, glow.alpha));
        g.addColorStop(1, rgba(glow.color, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(0, 0, glow.radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }
    ctx.restore();
  }

  /** a band of haze: transparent at its edges, fullest in the middle */
  private drawFog(ctx: CanvasRenderingContext2D, fog: SceneFog, sceneW: number) {
    const y0 = fog.from * SCENE_HEIGHT;
    const y1 = fog.to * SCENE_HEIGHT;
    const g = ctx.createLinearGradient(0, y0, 0, y1);
    g.addColorStop(0, rgba(fog.color, 0));
    g.addColorStop(0.5, rgba(fog.color, fog.alpha));
    g.addColorStop(1, rgba(fog.color, 0));
    ctx.fillStyle = g;
    ctx.fillRect(0, y0, sceneW, y1 - y0);
  }

  /** bubble streams rising off the reef, thinning as they climb */
  private drawBubbles(ctx: CanvasRenderingContext2D, sceneW: number) {
    ctx.save();
    for (const b of this.bubbles) {
      const a = 0.38 * Math.max(0, 1 - b.by / (SCENE_HEIGHT * 0.95));
      if (a <= 0.01) continue;
      const x = b.fx * sceneW + Math.sin(this.time * 2 + b.phase) * 6;
      const y = SCENE_HEIGHT - b.by;
      ctx.globalAlpha = a;
      ctx.strokeStyle = '#cfeeff';
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(x, y, b.r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = a * 0.3;
      ctx.fillStyle = '#cfeeff';
      ctx.fill();
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /** a faint shimmer of light drifting along the reef line */
  private drawCaustics(ctx: CanvasRenderingContext2D, sceneW: number) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 4; i++) {
      const fx = i * 0.27 + 0.1 + Math.sin(this.time * 0.05 + i * 1.7) * 0.02;
      const cx = (((fx % 1) + 1) % 1) * sceneW;
      const cy = SCENE_HEIGHT - 26 - (i % 2) * 30;
      const rx = 190 + (i % 3) * 70;
      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(1, 0.16);
      const g = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
      g.addColorStop(0, 'rgba(150, 225, 255, 0.055)');
      g.addColorStop(1, 'rgba(150, 225, 255, 0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(0, 0, rx, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    ctx.restore();
  }

  /** a shooting star: a bright head with a short fading trail */
  private drawMeteor(ctx: CanvasRenderingContext2D) {
    const m = this.meteor;
    if (!m) return;
    const a = meteorAlpha(m);
    const tx = m.x - m.vx * 0.09;
    const ty = m.y - m.vy * 0.09;
    ctx.save();
    const g = ctx.createLinearGradient(m.x, m.y, tx, ty);
    g.addColorStop(0, `rgba(255, 255, 255, ${0.85 * a})`);
    g.addColorStop(1, 'rgba(255, 255, 255, 0)');
    ctx.strokeStyle = g;
    ctx.lineWidth = 2.4;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(m.x, m.y);
    ctx.lineTo(tx, ty);
    ctx.stroke();
    ctx.globalAlpha = a;
    ctx.fillStyle = '#ffffff';
    ctx.shadowColor = 'rgba(255, 255, 255, 0.9)';
    ctx.shadowBlur = 8;
    ctx.beginPath();
    ctx.arc(m.x, m.y, 1.8, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  private drawStars(ctx: CanvasRenderingContext2D, sceneW: number) {
    const dim = starDim(this.weather, this.scene?.id);
    for (const g of this.stars) {
      for (const star of g.stars) {
        // wrapOffset lands in (-sceneW, 0] — a tiling start, not a
        // screen position; shift it back into the scene or every star
        // draws off the left edge
        const x = wrapOffset(star.x * sceneW - g.offset, sceneW) + sceneW;
        const tw = g.def.twinkle ? 0.7 + 0.3 * Math.sin(this.time * 1.7 + star.phase) : 1;
        ctx.globalAlpha = star.base * tw * dim;
        ctx.fillStyle = '#ffffff';
        const s = g.def.size;
        ctx.fillRect(x, star.y * SCENE_HEIGHT, s, s);
      }
    }
    ctx.globalAlpha = 1;
  }

  /** the vinyl moon: a pale disc with grooves, glowing a little —
   *  and at halloween the same record pressed in pumpkin orange */
  private drawMoon(ctx: CanvasRenderingContext2D, sceneW: number) {
    const moon = this.scene?.moon;
    if (!moon) return;
    const halloween = this.holiday === 'halloween' && this.scene?.id === 'city';
    const cx = moon.x * sceneW;
    const cy = moon.y * SCENE_HEIGHT;
    const r = moon.r;
    const glow = ctx.createRadialGradient(cx, cy, r * 0.4, cx, cy, r * 2.6);
    glow.addColorStop(0, halloween ? 'rgba(255, 166, 66, 0.4)' : 'rgba(240, 235, 255, 0.35)');
    glow.addColorStop(1, 'rgba(240, 235, 255, 0)');
    ctx.fillStyle = glow;
    ctx.fillRect(cx - r * 2.6, cy - r * 2.6, r * 5.2, r * 5.2);
    const disc = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.2, cx, cy, r);
    disc.addColorStop(0, halloween ? '#ffe3b3' : '#fdfaff');
    disc.addColorStop(1, halloween ? '#f59a3c' : '#cfc4ee');
    ctx.fillStyle = disc;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.clip();
    ctx.strokeStyle = halloween ? 'rgba(146, 64, 16, 0.3)' : 'rgba(90, 70, 160, 0.25)';
    ctx.lineWidth = 2;
    for (const gr of [0.82, 0.66, 0.5, 0.34]) {
      ctx.beginPath();
      ctx.arc(cx, cy, r * gr, 0, Math.PI * 2);
      ctx.stroke();
    }
    // a slow diagonal sheen sweeping the grooves, so the disc reads
    // as glossy vinyl under the light rather than a flat pale moon
    const sweep = Math.sin(this.time * 0.24) * r * 0.55;
    const sheen = ctx.createLinearGradient(
      cx - r + sweep,
      cy - r * 0.4,
      cx + r * 0.4 + sweep,
      cy + r,
    );
    sheen.addColorStop(0, 'rgba(255, 255, 255, 0)');
    sheen.addColorStop(0.5, 'rgba(255, 255, 255, 0.13)');
    sheen.addColorStop(1, 'rgba(255, 255, 255, 0)');
    ctx.fillStyle = sheen;
    ctx.fillRect(cx - r, cy - r, r * 2, r * 2);
    ctx.fillStyle = halloween ? '#5c2d10' : '#241447';
    ctx.beginPath();
    ctx.arc(cx, cy, r * 0.16, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  /** wind-blown mist bands crossing the skyline */
  private drawMist(ctx: CanvasRenderingContext2D) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const b of this.mist) {
      ctx.save();
      ctx.translate(b.x, b.y);
      ctx.scale(1, 0.18);
      const g = ctx.createRadialGradient(0, 0, 0, 0, 0, b.rx);
      g.addColorStop(0, 'rgba(206, 196, 255, 0.05)');
      g.addColorStop(1, 'rgba(206, 196, 255, 0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(0, 0, b.rx, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    ctx.restore();
  }

  /** rain on the street: a gloss of reflected light along the bottom */
  private drawStreetSheen(ctx: CanvasRenderingContext2D, sceneW: number) {
    const g = ctx.createLinearGradient(0, SCENE_HEIGHT - 90, 0, SCENE_HEIGHT);
    g.addColorStop(0, 'rgba(170, 200, 255, 0)');
    g.addColorStop(1, 'rgba(170, 200, 255, 0.09)');
    ctx.fillStyle = g;
    ctx.fillRect(0, SCENE_HEIGHT - 90, sceneW, 90);
  }

  /** diagonal rain streaks, trailing up-right against their fall */
  private drawRain(ctx: CanvasRenderingContext2D) {
    ctx.save();
    ctx.strokeStyle = 'rgba(190, 215, 255, 0.33)';
    ctx.lineWidth = 1.6;
    ctx.lineCap = 'round';
    ctx.beginPath();
    for (const d of this.rain) {
      ctx.moveTo(d.x, d.y);
      ctx.lineTo(d.x + d.len * 0.18, d.y - d.len);
    }
    ctx.stroke();
    ctx.restore();
  }

  /** snow, swaying on its way down */
  private drawSnow(ctx: CanvasRenderingContext2D) {
    ctx.save();
    ctx.fillStyle = '#ffffff';
    ctx.globalAlpha = 0.8;
    for (const f of this.snow) {
      const x = f.x + Math.sin(this.time * 0.7 + f.phase) * 14;
      ctx.beginPath();
      ctx.arc(x, f.y, f.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /** rain dimples blooming on the sea's surface band */
  private drawDimples(ctx: CanvasRenderingContext2D, sceneW: number) {
    ctx.save();
    ctx.strokeStyle = '#bfe6ff';
    ctx.lineWidth = 1.2;
    for (const d of this.dimples) {
      const n = Math.min(1, d.age / d.life);
      const rx = d.r * (0.35 + 0.65 * n);
      ctx.globalAlpha = 0.2 * (1 - n);
      ctx.beginPath();
      ctx.ellipse(d.fx * sceneW, d.fy * SCENE_HEIGHT * 0.42, rx, rx * 0.32, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /**
   * christmas lights strung along the street railing: colored dots
   * that scroll with the near strip and twinkle out of step, so the
   * whole street wears them.
   */
  private drawStringLights(ctx: CanvasRenderingContext2D, sceneW: number) {
    const layer = this.layers.find((l) => l.def.image === 'city-near.png');
    if (!layer) return;
    const y = SCENE_HEIGHT - 52;
    const colors = ['#ff5d5d', '#ffd166', '#7bf1a8', '#6ec3ff', '#ff9ff3'];
    const spacing = 46;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    const base = -(((layer.offset % spacing) + spacing) % spacing);
    for (let x = base, k = Math.round(layer.offset / spacing); x < sceneW; x += spacing, k++) {
      const color = colors[((k % colors.length) + colors.length) % colors.length];
      const tw = 0.6 + 0.4 * Math.sin(this.time * 2.2 + k * 1.7);
      const g = ctx.createRadialGradient(x, y, 0, x, y, 10);
      g.addColorStop(0, color);
      g.addColorStop(1, 'rgba(0, 0, 0, 0)');
      ctx.globalAlpha = 0.22 * tw;
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(x, y, 10, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 0.9 * tw;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /**
   * halloween on the skyline: one cluster of windows on the mid strip
   * burns pumpkin-orange and flickers like something is home.
   */
  private drawPumpkinWindows(ctx: CanvasRenderingContext2D, sceneW: number) {
    const layer = this.layers.find((l) => l.def.image === 'city-mid.png');
    if (!layer) return;
    const top = SCENE_HEIGHT - layer.h;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const t of mirrorTiles(-layer.offset, layer.w, sceneW)) {
      const fx = t.flip ? 1 - 0.42 : 0.42;
      const bx = t.x + fx * layer.w;
      const by = top + layer.h * 0.34;
      const flicker = 0.75 + 0.25 * Math.sin(this.time * 7.3) * Math.sin(this.time * 3.1);
      const g = ctx.createRadialGradient(bx + 14, by + 20, 0, bx + 14, by + 20, 62);
      g.addColorStop(0, `rgba(255, 122, 26, ${0.13 * flicker})`);
      g.addColorStop(1, 'rgba(255, 122, 26, 0)');
      ctx.fillStyle = g;
      ctx.fillRect(bx - 48, by - 42, 124, 124);
      ctx.fillStyle = `rgba(255, 138, 42, ${0.55 * flicker})`;
      for (let r = 0; r < 2; r++) {
        for (let c = 0; c < 2; c++) ctx.fillRect(bx + c * 17, by + r * 24, 11, 15);
      }
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /** fireworks: a rising rocket, then its burst of falling sparks */
  private drawFireworks(ctx: CanvasRenderingContext2D) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const fw of this.fireworks) {
      if (!fw.burst) {
        ctx.globalAlpha = 0.35;
        ctx.strokeStyle = '#ffe9b0';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(fw.x, fw.y + 30);
        ctx.lineTo(fw.x, fw.y);
        ctx.stroke();
        ctx.globalAlpha = 0.95;
        ctx.fillStyle = '#fff3c4';
        ctx.beginPath();
        ctx.arc(fw.x, fw.y, 3, 0, Math.PI * 2);
        ctx.fill();
      } else {
        for (const s of fw.sparks) {
          const n = s.age / s.life;
          if (n >= 1) continue;
          ctx.globalAlpha = (1 - n) * 0.95;
          ctx.fillStyle = s.color;
          ctx.beginPath();
          ctx.arc(s.x, s.y, 2.4, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /** soft shafts of light leaning down through the water */
  /** the bright band where the water meets the light, breathing slowly */
  private drawShimmer(ctx: CanvasRenderingContext2D, sceneW: number) {
    const h = 110;
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, 'rgba(190, 240, 255, 0.20)');
    grad.addColorStop(1, 'rgba(190, 240, 255, 0)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, sceneW, h);
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 7; i++) {
      const fx = ((this.time * (6 + i * 2.3) + i * 0.37 * sceneW * 1.3) % (sceneW + 300)) - 150;
      const fy = 10 + Math.sin(this.time * 0.4 + i * 1.7) * 7 + i * 9;
      const rx = 90 + (i % 3) * 50;
      const g = ctx.createRadialGradient(fx, fy, 0, fx, fy, rx);
      g.addColorStop(0, 'rgba(220, 250, 255, 0.10)');
      g.addColorStop(1, 'rgba(220, 250, 255, 0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.ellipse(fx, fy, rx, rx * 0.16, 0, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  /** one depth of drifting particulate */
  private drawMotes(ctx: CanvasRenderingContext2D, motes: Mote[], near: boolean) {
    const rgb = this.scene?.id === 'voyage' ? '216, 216, 255' : '190, 230, 255';
    for (const m of motes) {
      const breathe = 0.75 + 0.25 * Math.sin(this.time * 0.5 + m.phase);
      const a = (near ? 0.13 : 0.09) * breathe;
      ctx.fillStyle = `rgba(${rgb}, ${a.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(m.x, m.y, m.r, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  private drawRays(ctx: CanvasRenderingContext2D, sceneW: number) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    // wind leans the rays further and swings them wider; rain dims
    // them; halloween dims them further and turns them green
    const windy = this.weather === 'wind' && this.scene?.id === 'sea';
    const sway = Math.sin(this.time * (windy ? 0.16 : 0.11)) * (windy ? 54 : 30);
    const halloween = this.holiday === 'halloween' && this.scene?.id === 'sea';
    const dim =
      (this.weather === 'rain' && this.scene?.id === 'sea' ? 0.55 : 1) * (halloween ? 0.55 : 1);
    const rayRGB = halloween ? '130, 255, 180' : '140, 220, 255';
    for (let i = 0; i < 5; i++) {
      const x = ((i * 0.23 + 0.06) % 1) * sceneW + sway * (i % 2 ? 1 : -0.6);
      const wTop = 40 + (i % 3) * 26;
      const grad = ctx.createLinearGradient(0, 0, 0, SCENE_HEIGHT * 0.75);
      grad.addColorStop(0, `rgba(${rayRGB}, ${0.1 * dim})`);
      grad.addColorStop(1, `rgba(${rayRGB}, 0)`);
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x + wTop, 0);
      ctx.lineTo(x + wTop + 150, SCENE_HEIGHT * 0.75);
      ctx.lineTo(x + 40, SCENE_HEIGHT * 0.75);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  private drawSprite(ctx: CanvasRenderingContext2D, sp: SpriteRun) {
    if (!sp.active) return;
    const def = sp.def;
    const w = def.width * sp.scaleMul;
    const { h } = sp.aspect ? { h: w * sp.aspect } : spriteSize(sp.img, w);
    // a windy city sways whatever flies over it (the blimp, in practice)
    const swayMul =
      this.weather === 'wind' && this.scene?.id === 'city' && def.y !== 'ground' ? 1.7 : 1;
    // a pulsing jelly's rise comes from its own cycle, not the bob
    const bob =
      def.bob && !def.pulse
        ? Math.sin(this.time * (def.bobSpeed ?? 0.5) + sp.phase) * def.bob * swayMul
        : 0;
    let cy =
      def.y === 'ground'
        ? SCENE_HEIGHT - (def.groundOffset ?? 0) - h / 2
        : def.y * SCENE_HEIGHT + bob + sp.yOff;
    // a bat's path is a flutter, not a line
    if (def.flutter) cy += Math.sin(sp.x * 0.045 + sp.phase * 3) * def.flutter;
    let alpha = (def.opacity ?? 1) * sp.opacityMul;
    // the looming shapes fade in out of the murk and back into it
    if (def.fade) {
      const sceneW = this.sceneWidth();
      alpha *= fadeAlpha((sp.x + w / 2) / (sceneW + w));
    }
    ctx.globalAlpha = alpha;
    // the sprite art faces left; flip mirrors it for rightward travel
    // so everything moves head-first
    const flip = def.behavior ? sp.faceFlip : def.flip && sp.speed > 0;
    const cx = sp.x + (def.behavior === 'dart' ? sp.dartX : 0);
    ctx.save();
    ctx.translate(cx, cy);
    if (flip) ctx.scale(-1, 1);
    if (def.spin) ctx.rotate(this.time * def.spin + sp.phase);
    else if (def.wobble) ctx.rotate(wobbleAngle(sp.dist, sp.phase, def.wobble));
    if (def.flap) ctx.scale(1, flapScale(this.time, sp.phase, def.flap));
    if (sp.ringParts) this.drawRingedPlanet(ctx, sp.ringParts, w, h);
    else if (def.pulse && sp.underImg) this.drawJelly(ctx, sp, w, h);
    else if (def.swim) this.drawSwimming(ctx, sp, w, h);
    else ctx.drawImage(sp.img, -w / 2, -h / 2, w, h);
    ctx.restore();
    // the hover cone and the blink light live in the world, not in
    // the sprite's own tumble or mirror
    if (def.hover && sp.hoverLeft > 0) this.drawHoverCone(ctx, sp, cx, cy, w, h);
    if (def.blink) this.drawBlink(ctx, sp, cx, cy, w, h, alpha);
    ctx.globalAlpha = 1;
  }

  /**
   * a fish drawn in vertical slices, each slice offset by the swim
   * wave: the head holds its line and the tail sweeps, so the body
   * genuinely undulates instead of gliding like a cutout.
   */
  private drawSwimming(ctx: CanvasRenderingContext2D, sp: SpriteRun, w: number, h: number) {
    const img = sp.img;
    const { w: iw, h: ih } = natSize(img);
    if (!iw || !ih) return;
    const slices = 10;
    const phase = this.time * 5.2 + sp.phase * 2;
    const amp = sp.def.swim ?? 0;
    for (let i = 0; i < slices; i++) {
      const f0 = i / slices;
      const off = swimOffset(f0 + 0.5 / slices, phase, amp);
      ctx.drawImage(
        img,
        f0 * iw,
        0,
        iw / slices,
        ih,
        -w / 2 + f0 * w,
        -h / 2 + off,
        w / slices + 0.6,
        h,
      );
    }
  }

  /**
   * a jellyfish in two pieces. the tentacles hang from the bell's
   * underside, drawn in horizontal slices that sway on a traveling
   * sine; their length and spread breathe with the pulse, lagging the
   * bell — bunched and drawn up at the contraction, long and loose on
   * the glide. the bell rides on top, squeezing as the contraction
   * lifts the whole animal.
   */
  private drawJelly(ctx: CanvasRenderingContext2D, sp: SpriteRun, w: number, totalH: number) {
    const under = sp.underImg;
    if (!under) return;
    const bell = sp.img;
    const { w: natW, h: bellNatH } = natSize(bell);
    const { h: tentNatH } = natSize(under);
    if (!natW || !tentNatH) return;
    const s = w / natW;
    const bellH = bellNatH * s;
    const tentH = tentNatH * s;
    const shared = (sp.def.undersideOverlap ?? 0) * tentH;
    const cycle = this.time / 2.6 + sp.phase;
    const { contract } = jellyPulse(cycle);
    const shape = tentacleShape(cycle);
    // the contraction is the lift; the relax is the settle back down
    const top = -totalH / 2 - contract * totalH * 0.07;
    const tentTop = top + bellH - shared;
    const drawnTentH = tentH * shape.scaleY;
    const { w: uw, h: uh } = natSize(under);
    const slices = 9;
    for (let i = 0; i < slices; i++) {
      const f0 = i / slices;
      const off = tentacleSway(f0 + 0.5 / slices, this.time * 0.9 + sp.phase * 2, shape.swayAmp);
      ctx.drawImage(
        under,
        0,
        f0 * uh,
        uw,
        uh / slices,
        (-w * shape.scaleX) / 2 + off,
        tentTop + f0 * drawnTentH,
        w * shape.scaleX,
        drawnTentH / slices + 0.6,
      );
    }
    // the bell, pivoting on its rim so it stays joined to the
    // tentacles as it squeezes
    ctx.save();
    ctx.translate(0, top + bellH);
    ctx.scale(1 - 0.12 * contract, 1 + 0.09 * contract);
    ctx.drawImage(bell, -w / 2, -bellH, w, bellH);
    ctx.restore();
  }

  /** the soft cone of light a hovering visitor pours onto the street */
  private drawHoverCone(
    ctx: CanvasRenderingContext2D,
    sp: SpriteRun,
    cx: number,
    cy: number,
    w: number,
    h: number,
  ) {
    const total = sp.def.hover ?? 0;
    const fade = Math.min(1, (total - sp.hoverLeft) * 2.2, sp.hoverLeft * 1.6);
    if (fade <= 0) return;
    const topY = cy + h * 0.3;
    const botY = topY + w * 1.2;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    const g = ctx.createLinearGradient(0, topY, 0, botY);
    g.addColorStop(0, `rgba(190, 240, 255, ${0.16 * fade})`);
    g.addColorStop(1, 'rgba(190, 240, 255, 0)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(cx - w * 0.14, topY);
    ctx.lineTo(cx + w * 0.14, topY);
    ctx.lineTo(cx + w * 0.52, botY);
    ctx.lineTo(cx - w * 0.52, botY);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  /** a satellite's navigation light, blinking at its top corner */
  private drawBlink(
    ctx: CanvasRenderingContext2D,
    sp: SpriteRun,
    cx: number,
    cy: number,
    w: number,
    h: number,
    alpha: number,
  ) {
    const a = blinkAlpha(this.time, sp.phase) * alpha;
    if (a <= 0.02) return;
    ctx.save();
    ctx.globalAlpha = a;
    ctx.fillStyle = '#ffb3b3';
    ctx.shadowColor = 'rgba(255, 120, 120, 0.9)';
    ctx.shadowBlur = 7;
    ctx.beginPath();
    ctx.arc(cx + w * 0.3, cy - h * 0.3, 3.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  /**
   * a ringed planet in three passes: the whole ring behind the disc
   * (the far arc, plus the near arc where it swings clear of the disc's
   * edge), the disc, then the near arc over the disc's face — the band
   * redrawn at split time, clipped here to the disc and to the near
   * side of the ring's tilt.
   */
  private drawRingedPlanet(ctx: CanvasRenderingContext2D, parts: RingParts, w: number, h: number) {
    const alpha = ctx.globalAlpha;
    const discCx = (PLANET_ART.discCx - 0.5) * w;
    const discCy = (PLANET_ART.discCy - 0.5) * h;
    const discRx = PLANET_ART.discRx * w;
    const discRy = PLANET_ART.discRy * h;
    const ringCx = (PLANET_ART.ringCx - 0.5) * w;
    const ringCy = (PLANET_ART.ringCy - 0.5) * h;
    ctx.globalAlpha = alpha * 0.88;
    ctx.drawImage(parts.ring, -w / 2, -h / 2, w, h);
    ctx.globalAlpha = alpha;
    ctx.drawImage(parts.disc, -w / 2, -h / 2, w, h);
    // shade the disc itself, clipped to its face: a terminator pooling
    // away from the upper-left light, and a rim of atmosphere glowing
    // along the lit limb
    ctx.save();
    ctx.beginPath();
    ctx.ellipse(discCx, discCy, discRx, discRy, 0, 0, Math.PI * 2);
    ctx.clip();
    const term = ctx.createRadialGradient(
      discCx - discRx * 1.05,
      discCy - discRy * 0.8,
      discRx * 0.5,
      discCx - discRx * 0.2,
      discCy - discRy * 0.1,
      discRx * 2.1,
    );
    term.addColorStop(0, 'rgba(10, 5, 28, 0)');
    term.addColorStop(1, 'rgba(10, 5, 28, 0.55)');
    ctx.fillStyle = term;
    ctx.fillRect(discCx - discRx, discCy - discRy, discRx * 2, discRy * 2);
    // a whisper of banding across the face, clipped to the disc, so
    // it reads as a gas giant's weather rather than a billiard ball
    for (const band of [
      { fy: -0.34, alpha: 0.07, col: '230, 220, 255' },
      { fy: -0.02, alpha: 0.05, col: '255, 240, 214' },
      { fy: 0.36, alpha: 0.06, col: '196, 178, 240' },
    ]) {
      ctx.beginPath();
      ctx.ellipse(discCx, discCy + discRy * band.fy, discRx, discRy * 0.16, 0, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${band.col}, ${band.alpha})`;
      ctx.fill();
    }
    ctx.beginPath();
    ctx.ellipse(discCx, discCy, discRx * 0.985, discRy * 0.985, 0, Math.PI * 1.02, Math.PI * 1.52);
    ctx.strokeStyle = 'rgba(216, 196, 255, 0.55)';
    ctx.lineWidth = 4;
    ctx.shadowColor = 'rgba(190, 170, 255, 0.8)';
    ctx.shadowBlur = 9;
    ctx.stroke();
    ctx.restore();
    ctx.save();
    ctx.beginPath();
    ctx.ellipse(discCx, discCy, discRx * 1.02, discRy * 1.02, 0, 0, Math.PI * 2);
    ctx.clip();
    const bound = Math.max(w, h) * 2;
    ctx.translate(ringCx, ringCy);
    ctx.rotate(PLANET_ART.ringTilt);
    ctx.beginPath();
    ctx.rect(-bound, 0, bound * 2, bound * 2);
    ctx.clip();
    ctx.rotate(-PLANET_ART.ringTilt);
    ctx.translate(-ringCx, -ringCy);
    // the ring's own shadow falls across the disc first, cast away
    // from the light, then the lit front arc over it
    ctx.globalAlpha = alpha * 0.34;
    ctx.drawImage(parts.shadow, -w / 2 + discRx * 0.14, -h / 2 + discRy * 0.22, w, h);
    ctx.globalAlpha = alpha * 0.88;
    ctx.drawImage(parts.front, -w / 2, -h / 2, w, h);
    ctx.restore();
    ctx.globalAlpha = alpha;
  }

  private drawClock(ctx: CanvasRenderingContext2D, sceneW: number) {
    const now = new Date();
    const text = now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    ctx.globalAlpha = 0.55;
    ctx.fillStyle = '#ffffff';
    ctx.font = '300 44px system-ui, sans-serif';
    ctx.textAlign = 'right';
    const drift = clockDrift(this.time);
    ctx.fillText(text, sceneW - 48 + drift.dx, 84 + drift.dy);
    ctx.textAlign = 'left';
    ctx.globalAlpha = 1;
  }
}
