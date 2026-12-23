import type { HolidayId } from './holidays';
/**
 * the screensaver's canvas renderer: framework-free, one scene at a
 * time. everything is drawn in scene units (the scene is 1080 tall, the
 * width follows the screen's aspect) so a manifest means the same thing
 * at any size. ground layers all sit on the one bottom baseline and
 * mirror-tile sideways, so the scroll never ends and never shelves.
 */
import type { SaverWeather, LocalWeather } from './weather';

import { workshopTime } from './city-seasons';
import { DENSITY_STEPS, FramePacer, type FrameProbe } from './frame-stats';
import {
  bake,
  clearGlowSprites,
  Journey,
  release,
  solarHour,
  type Baked,
  type Banner,
} from './journey';
import {
  MAX_SCENE_DIM,
  SCENE_HEIGHT,
  type KitbashSign,
  type SceneDef,
  type SceneFog,
  type SceneLayer,
  type SceneSprite,
} from './scenes';
import { drawToybox } from './toybox';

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

/**
 * Where along its cycle a scrolling plane starts on a given open:
 * uniform over the cycle, drawn from the open's seeded rng. The
 * layout itself never changes — the offset only chooses which
 * district or zone the first frame is standing in, so the
 * waterfront (or the wreck, or the abyss) is minutes away at most
 * instead of whenever the cycle happens to reach it from zero.
 */
export function startOffset(rand: () => number, width: number): number {
  return width > 0 ? rand() * width : 0;
}

/**
 * Which look a sprite instance wears, out of `looks` looks: the
 * preferred one, unless a sibling on screen already wears it and
 * another look is free — two of the same species in one frame
 * should read as two individuals, not one fish pasted twice. When
 * every look is taken (more instances than looks), the preference
 * stands; there is nothing better to deal.
 */
export function pickArtIndex(looks: number, inUse: ReadonlySet<number>, preferred: number): number {
  if (looks <= 0) return 0;
  const want = ((preferred % looks) + looks) % looks;
  if (!inUse.has(want)) return want;
  for (let i = 0; i < looks; i++) {
    if (!inUse.has(i)) return i;
  }
  return want;
}

/* ------------------------------------------------------------------ */
/* depth grading: every drawable sits on a depth plane and melts      */
/* toward the scene's haze the farther away the plane is              */
/* ------------------------------------------------------------------ */

export interface DepthGrade {
  color: string;
  amount: number;
}

/**
 * the grade a layer draws under. an explicit manifest tint always
 * wins (some art is tuned by hand); otherwise the
 * layer's depth plane against the scene haze decides.
 */
export function layerGrade(scene: SceneDef, layer: SceneLayer): DepthGrade | null {
  if (layer.tint) return { color: layer.tint, amount: layer.tintAmount ?? 0 };
  if (layer.depth !== undefined && scene.haze) {
    return {
      color: scene.haze,
      amount: (1 - layer.depth) * (scene.hazeAmount ?? 0.6),
    };
  }
  return null;
}

/**
 * the grade a sprite draws under: its own tint (or palette) if it has
 * one, else its depth plane against the scene haze, softened a touch
 * so residents stay readable.
 */
export function spriteGrade(scene: SceneDef, sp: SceneSprite): DepthGrade | null {
  if (sp.tint) return { color: sp.tint, amount: sp.tintAmount ?? 0 };
  if (sp.tints?.length) return null;
  if (sp.depth !== undefined && scene.haze) {
    return {
      color: scene.haze,
      amount: (1 - sp.depth) * (scene.hazeAmount ?? 0.6) * 0.8,
    };
  }
  return null;
}

/**
 * the grade wash's gradient stops over a kitbash band: the wash
 * must arrive from nothing — a wash that starts at full strength
 * at the band's top edge draws a hard line across the sky and the
 * band reads as a rectangle pasted behind the skyline. the first
 * stretch of the band is clear sky, then the grade eases in.
 */
export function kitWashStops(gradeAmount: number): { offset: number; alpha: number }[] {
  return [
    { offset: 0, alpha: 0 },
    { offset: 0.18, alpha: gradeAmount * 0.82 },
    { offset: 1, alpha: gradeAmount },
  ];
}

/* ------------------------------------------------------------------ */
/* per-instance jitter: seeded rolls so no two instances are clones   */
/* ------------------------------------------------------------------ */

/** warm/cool temperature bakes; null entries keep some instances clean */
export const JITTER_TINTS: (string | null)[] = [
  '#ffb37a',
  '#7ab8ff',
  '#ff8ad8',
  '#a0ffd8',
  null,
  null,
];

export function jitterTint(rand: () => number): string | null {
  return JITTER_TINTS[Math.floor(rand() * JITTER_TINTS.length) % JITTER_TINTS.length] ?? null;
}

/** a small scale spread, ±7% at full jitter */
export function jitterScale(rand: () => number, jitter: number): number {
  return 1 + (rand() * 2 - 1) * 0.07 * jitter;
}

/* ------------------------------------------------------------------ */
/* kitbash assembly: buildings built from parts, never tiled, never   */
/* mirrored                                                           */
/* ------------------------------------------------------------------ */

export interface KitPartSize {
  w: number;
  h: number;
  /**
   * roofs only: the drawn width never exceeds this fraction of the
   * building's width (equipment and blade signs are capped; the
   * height follows the width down, keeping the art's aspect)
   */
  capFrac?: number;
}

export interface KitBuilding {
  /** left edge inside the cycle */
  x: number;
  /** front width in scene units */
  w: number;
  base: number;
  mids: number[];
  roof: number;
  /**
   * the building's total drawn height, predicted by the builder with
   * the exact arithmetic the drawer uses (part heights, roof cap,
   * tucks): the two can never drift apart again
   */
  height: number;
  /** 0..1 per-building shade roll (facade shading + side darkness) */
  shade: number;
  /** -1..1 warm/cool roll for the facade tint */
  warm: number;
}

/**
 * an open stretch inside a cycle where no buildings roll: a park, a
 * river gap. the place itself is the content — ground art spanning
 * the stretch, open water under it, or simply a see-through to the
 * planes behind.
 */
export interface KitOpenStretch {
  /** left edge inside the cycle */
  x: number;
  /** the stretch's width in scene units */
  w: number;
  /** ground art spanning the stretch (a bridge, a promenade, a park) */
  art?: string;
  /** backdrop art behind the ground art (the far shore's skyline) */
  backArt?: string;
  /** open water fills the ground under the art (the bay) */
  water?: boolean;
  /** the water draws in front, over the street (the near waterfront) */
  front?: boolean;
}

/** one district's stretch of a cycle, kept for tests and debugging */
export interface KitSegment {
  x: number;
  w: number;
  /** the district's name ('' when the layer rolls district-free) */
  district: string;
}

/**
 * one district of a cycle, with its pools already resolved to
 * indices into the layer's part pools (a district only ever rolls
 * parts its own plane carries)
 */
export interface KitDistrictOpt {
  name: string;
  minLength: number;
  maxLength: number;
  bases?: number[];
  mids?: number[];
  roofs?: number[];
  heightScale?: number;
  /** the whole stretch is this ground strip instead of buildings */
  strip?: string;
  gap?: {
    minLength: number;
    maxLength: number;
    art?: string;
    artAlt?: string;
    backArt?: string;
    water?: boolean;
    front?: boolean;
  };
}

export interface KitbashCycle {
  buildings: KitBuilding[];
  /** open stretches (parks, river gaps) in cycle order */
  opens: KitOpenStretch[];
  /** the district stretches the cycle was laid out in */
  segments: KitSegment[];
  /** total cycle width in scene units */
  width: number;
}

/** the skyline cycle is long: minutes of scroll before it repeats */
export const KITBASH_CYCLE_MIN = 6000;

/** each part tucks into the one below by this slice of its own height */
export const KIT_TUCK = 0.07;

/**
 * a roof is a rooftop structure, not a second building: its drawn
 * height never exceeds this fraction of the building's width, however
 * tall the art is, so a spotlight or a machine housing sits on the
 * roof at rooftop scale instead of dwarfing the facade under it
 */
export const KIT_ROOF_MAX_FRAC = 0.85;

/** one part's drawn height at a building width, before the tuck */
export function kitPartHeight(part: KitPartSize, w: number, roof: boolean): number {
  const raw = part.w > 0 ? (w * part.h) / part.w : 0;
  if (!roof) return raw;
  let h = Math.min(raw, w * KIT_ROOF_MAX_FRAC);
  // a width-capped roof shrinks in both dimensions: the cap is on
  // the drawn width, and the height follows it down at the art's
  // own aspect, so a capped fan pair stays a fan pair, only smaller
  if (part.capFrac && part.w > 0 && part.h > 0) {
    const drawnW = (h * part.w) / part.h;
    const maxW = w * part.capFrac;
    if (drawnW > maxW) h = (maxW * part.h) / part.w;
  }
  return h;
}

/**
 * a roof's drawn width: its height-capped size at the building's
 * aspect, and never wider than the building's own front — a roof
 * that spills past the silhouette under it reads as a floating slab
 * in the sky gaps, so the front width is a hard clamp, not a hope.
 * a part's own width cap (equipment, blade signs) binds tighter.
 */
export function kitRoofDrawWidth(part: KitPartSize, w: number): number {
  if (part.w <= 0 || part.h <= 0) return w;
  const h = kitPartHeight(part, w, true);
  return Math.min((h * part.w) / part.h, w);
}

/** a stack's drawn total: the first part whole, the rest tucked */
export function kitStackTotal(partHeights: number[]): number {
  return partHeights.reduce((sum, h, i) => sum + (i === 0 ? h : h * (1 - KIT_TUCK)), 0);
}

/** every index of a pool, as a pickable subset */
const allIndices = (count: number): number[] => Array.from({ length: count }, (_, i) => i);

/** a random member of a subset that differs from both avoided indices */
function pickAvoiding(
  rand: () => number,
  subset: number[],
  avoidA: number,
  avoidB: number,
): number {
  const both = subset.filter((i) => i !== avoidA && i !== avoidB);
  if (both.length) return both[Math.floor(rand() * both.length)];
  const one = subset.filter((i) => i !== avoidA);
  if (one.length) return one[Math.floor(rand() * one.length)];
  return subset[0];
}

/**
 * roll one full skyline cycle: each building gets a base, a stack of
 * mid sections reaching a per-building target height, and a roof. no
 * two neighbours share a base, and no roof repeats back to back —
 * including across the cycle seam, where the last building stands
 * next to the first — so the skyline never falls into a copy-paste
 * rhythm, and nothing is ever mirrored. the builder predicts each
 * building's drawn height exactly (roof included, same tucks as the
 * drawer), and a band's height ceiling stops the stacker rather than
 * letting a tower outgrow its sky.
 *
 * signature parts (opts.signature, as pool indices) play by a second
 * rule: a signature piece may not appear again within
 * opts.signatureGap units of its last appearance in the cycle, so
 * the pieces a viewer actually remembers — a neon arrow, a glass
 * gable — never show twice inside one screenful.
 *
 * districts (opts.districts) lay the cycle out as a journey: the
 * district list is shuffled into passes — every district appears
 * once per pass, and a pass never opens with the district the last
 * pass closed on — and each district's stretch rolls its buildings
 * from its own themed sub-pools while target heights ease toward
 * the district's scale, so one part of town steps into the next. a
 * district can open the ground up instead: a strip stretch (a park)
 * or a gap inside it (the river, with the bridge across) rolls no
 * buildings at all, just the place.
 *
 * a gap place can demand recurrence (opts.minGapSegments): the
 * layout then keeps laying passes past cycleMin until the cycle
 * holds that many gap stretches, so the place is a part of town
 * the viewer keeps arriving at, not a once-a-cycle rumour.
 */
export function buildKitbashCycle(
  parts: { bases: KitPartSize[]; mids: KitPartSize[]; roofs: KitPartSize[] },
  opts: {
    minWidth: number;
    maxWidth: number;
    targetHeight: number;
    maxHeight?: number;
    signature?: {
      bases?: Set<number>;
      mids?: Set<number>;
      roofs?: Set<number>;
    };
    signatureGap?: number;
    /** roof pool indices the roller keeps rare (see rollBuilding) */
    rareRoofs?: Set<number>;
    districts?: KitDistrictOpt[];
    /** how much skyline to lay out before the cycle repeats */
    cycleMin?: number;
    /**
     * the least number of gap stretches the finished cycle must
     * hold: a district with a gap is a place, and a place the cycle
     * reaches only once is a rumour — the layout keeps laying
     * passes until the place has genuinely recurred this many
     * times (only counts when some district carries a gap)
     */
    minGapSegments?: number;
  },
  rand: () => number,
): KitbashCycle {
  const buildings: KitBuilding[] = [];
  const opens: KitOpenStretch[] = [];
  const segments: KitSegment[] = [];
  if (!parts.bases.length || !parts.mids.length || !parts.roofs.length) {
    return { buildings, opens, segments, width: 1 };
  }
  const ceiling = opts.maxHeight ?? Infinity;
  /** the exact drawn total of one stack, as the drawer will render it */
  const stackTotal = (w: number, base: number, mids: number[], roof: number): number =>
    kitStackTotal([
      kitPartHeight(parts.bases[base], w, false),
      ...mids.map((m) => kitPartHeight(parts.mids[m], w, false)),
      kitPartHeight(parts.roofs[roof], w, true),
    ]);
  /** the shortest mid in a subset that keeps the stack under the ceiling, or -1 */
  const fittingMid = (subset: number[], w: number, total: number, avoid: number): number => {
    let best = -1;
    let bestAdd = Infinity;
    for (const i of subset) {
      if (i === avoid) continue;
      const add = kitPartHeight(parts.mids[i], w, false) * (1 - KIT_TUCK);
      if (total + add <= ceiling && add < bestAdd) {
        best = i;
        bestAdd = add;
      }
    }
    return best;
  };
  // signature spacing: where each signature part last appeared, by
  // pool kind and index; a fresh roll that lands too soon after the
  // last sighting is re-rolled away from the part
  const sigGap = opts.signatureGap ?? 2200;
  const sigSet = (kind: 'base' | 'mid' | 'roof') =>
    kind === 'base'
      ? opts.signature?.bases
      : kind === 'mid'
        ? opts.signature?.mids
        : opts.signature?.roofs;
  const lastSig = new Map<string, number>();
  const sigConflict = (kind: 'base' | 'mid' | 'roof', idx: number, at: number): boolean => {
    if (!sigSet(kind)?.has(idx)) return false;
    const last = lastSig.get(`${kind}:${idx}`);
    return last !== undefined && at - last < sigGap;
  };
  const noteSig = (kind: 'base' | 'mid' | 'roof', idx: number, at: number) => {
    if (sigSet(kind)?.has(idx)) lastSig.set(`${kind}:${idx}`, at);
  };
  const pickSig = (
    kind: 'base' | 'mid' | 'roof',
    subset: number[],
    avoid: number,
    at: number,
  ): number => {
    let pick = pickAvoiding(rand, subset, avoid, -1);
    // a couple of re-rolls is plenty: pools are wide, and a part that
    // still conflicts after them is a degenerate pool, not a rhythm.
    // the re-roll avoids the neighbour too, so chasing distance from
    // the last sighting never breaks the no-repeat rule
    for (let tries = 0; tries < 3 && sigConflict(kind, pick, at); tries++) {
      pick = pickAvoiding(rand, subset, avoid, pick);
    }
    return pick;
  };
  const ALL = {
    bases: allIndices(parts.bases.length),
    mids: allIndices(parts.mids.length),
    roofs: allIndices(parts.roofs.length),
  };
  // the pool subset each building was rolled from, parallel to
  // buildings: the seam fix re-rolls the last building from its own
  // district's pools, not the whole layer's
  const subsets: { bases: number[]; mids: number[]; roofs: number[] }[] = [];
  let x = 0;
  let prevBase = -1;
  let prevRoof = -1;
  // the running height scale: each building eases it toward the
  // current district's scale, so district boundaries step the
  // skyline up or down over a few buildings instead of jumping
  let scale = 1;
  const rollBuilding = (
    subset: { bases: number[]; mids: number[]; roofs: number[] },
    targetScale: number,
  ): void => {
    scale += (targetScale - scale) * 0.45;
    const w = opts.minWidth + rand() * (opts.maxWidth - opts.minWidth);
    const base = pickSig('base', subset.bases, prevBase, x);
    let roof = pickSig('roof', subset.roofs, prevRoof, x);
    // a rare roof stays rare: most rolls that land on one re-roll
    // away, and a narrow building never keeps one at all — a
    // signature sight is a sighting, not a rhythm. the re-roll
    // picks from the common roofs only, so it cannot deal the
    // same rarity straight back
    if (opts.rareRoofs?.has(roof)) {
      const narrow = w < (opts.minWidth + opts.maxWidth) / 2;
      if (narrow || rand() < 0.6) {
        const commons = subset.roofs.filter((i) => !opts.rareRoofs!.has(i));
        if (commons.length) roof = pickSig('roof', commons, prevRoof, x);
      }
    }
    noteSig('base', base, x);
    noteSig('roof', roof, x);
    const target = opts.targetHeight * (0.72 + rand() * 0.6) * scale;
    const mids: number[] = [];
    let total = stackTotal(w, base, mids, roof);
    let prevMid = -1;
    while (total < target && mids.length < 6) {
      let mid = pickSig('mid', subset.mids, prevMid, x);
      let add = kitPartHeight(parts.mids[mid], w, false) * (1 - KIT_TUCK);
      if (total + add > ceiling) {
        // the rolled section would break the band's ceiling: swap in
        // the shortest section that fits, or stop stacking entirely
        const fit = fittingMid(subset.mids, w, total, prevMid);
        if (fit < 0) break;
        mid = fit;
        add = kitPartHeight(parts.mids[mid], w, false) * (1 - KIT_TUCK);
      }
      mids.push(mid);
      noteSig('mid', mid, x);
      prevMid = mid;
      total += add;
    }
    buildings.push({
      x,
      w,
      base,
      mids,
      roof,
      height: total,
      shade: rand(),
      warm: rand() * 2 - 1,
    });
    subsets.push(subset);
    // flat frontal: buildings stand shoulder to shoulder, a breath
    // of street between fronts — no side faces, no fake depth
    x += w + 2 + rand() * 10;
    prevBase = base;
    prevRoof = roof;
  };
  const districts = opts.districts?.length ? opts.districts : null;
  const cycleMin = opts.cycleMin ?? KITBASH_CYCLE_MIN;
  /** alternates a gap's two ground arts down the cycle */
  let gapFlip = false;
  if (!districts) {
    while (x < cycleMin) rollBuilding(ALL, 1);
    segments.push({ x: 0, w: x, district: '' });
  } else {
    let lastName = '';
    let gapSegments = 0;
    // the layout stops at cycleMin — unless the def demands the
    // cycle's gap places recur (minGapSegments), in which case it
    // keeps laying whole passes until they have. the pass cap is
    // the hang guard: a def asking for recurrences its districts
    // can never roll still terminates
    const gapMin = Math.max(0, Math.floor(opts.minGapSegments ?? 0));
    const hasGap = districts.some((d) => d.gap);
    let passes = 0;
    while (x < cycleMin || (hasGap && gapSegments < gapMin && passes < 12)) {
      passes++;
      const order = [...districts];
      for (let i = order.length - 1; i > 0; i--) {
        const j = Math.floor(rand() * (i + 1));
        const tmp = order[i];
        order[i] = order[j];
        order[j] = tmp;
      }
      if (order.length > 1 && order[0].name === lastName) {
        const tmp = order[0];
        order[0] = order[1];
        order[1] = tmp;
      }
      for (const d of order) {
        const segStart = x;
        const segLen = d.minLength + rand() * (d.maxLength - d.minLength);
        const segEnd = segStart + segLen;
        segments.push({ x: segStart, w: segLen, district: d.name });
        lastName = d.name;
        if (d.strip) {
          // the whole stretch is open ground: a park where the
          // foreground steps aside and the town carries on behind
          opens.push({ x: segStart, w: segLen, art: d.strip });
          x = segEnd;
          continue;
        }
        const subset = {
          bases: d.bases?.length ? d.bases : ALL.bases,
          mids: d.mids?.length ? d.mids : ALL.mids,
          roofs: d.roofs?.length ? d.roofs : ALL.roofs,
        };
        const targetScale = d.heightScale ?? 1;
        let fillEnd = segEnd;
        let gapStart = -1;
        let gapLen = 0;
        if (d.gap) {
          gapLen = Math.min(
            d.gap.minLength + rand() * (d.gap.maxLength - d.gap.minLength),
            segLen - 300,
          );
          if (gapLen >= 250) {
            // the gap sits inside the stretch with buildings on both
            // banks, its position rolled within the slack
            const slack = segLen - gapLen;
            gapStart = segStart + slack * (0.3 + rand() * 0.4);
            fillEnd = gapStart;
          } else {
            gapLen = 0;
          }
        }
        while (x < fillEnd) rollBuilding(subset, targetScale);
        if (gapStart >= 0) {
          gapSegments++;
          const open: KitOpenStretch = { x: gapStart, w: gapLen };
          if (d.gap?.art) {
            open.art = gapFlip && d.gap.artAlt ? d.gap.artAlt : d.gap.art;
            if (d.gap.artAlt) gapFlip = !gapFlip;
          }
          if (d.gap?.backArt) open.backArt = d.gap.backArt;
          if (d.gap?.water) open.water = true;
          if (d.gap?.front) open.front = true;
          opens.push(open);
          // the last building before the gap may lean a little past
          // its start — the cleanup pass below drops it rather than
          // let it paint over the water; the far bank resumes after
          x = Math.max(x, gapStart + gapLen);
          while (x < segEnd) rollBuilding(subset, targetScale);
        }
        if (x < segEnd) x = segEnd;
      }
    }
  }
  // no building paints over an open stretch: the fill rolls stop
  // at a stretch's nominal start, but a building's own width can
  // carry it past — over the bridge, into the park, across the
  // promenade. rather than clip a facade mid-face, the overhanging
  // building never lands at all: the bank beside the water reads
  // ragged, like a real one, and the place stays a place
  if (opens.length) {
    const keep = buildings.map((b) => !opens.some((o) => b.x < o.x + o.w && b.x + b.w > o.x));
    if (keep.some((k) => !k)) {
      const bs = buildings.filter((_, i) => keep[i]);
      const ss = subsets.filter((_, i) => keep[i]);
      buildings.length = 0;
      buildings.push(...bs);
      subsets.length = 0;
      subsets.push(...ss);
    }
  }
  // re-picks (here and at the seam) never land on a rare roof: the
  // rarity rule is the roller's, and a repair that deals the arrow
  // onto a narrow front undoes it
  const commonRoofs = (pool: number[]): number[] => {
    if (!opts.rareRoofs?.size) return pool;
    const filtered = pool.filter((i) => !opts.rareRoofs!.has(i));
    return filtered.length ? filtered : pool;
  };
  // dropping a building can seat two lookalikes side by side, so
  // the no-repeat rule is re-checked across the whole cycle: a new
  // clash re-rolls against both of its neighbours (the wrap pair
  // is the seam fix's job, below)
  for (let i = 0; i + 1 < buildings.length; i++) {
    const a = buildings[i];
    const b = buildings[i + 1];
    const next = buildings[i + 2];
    const sub = subsets[i + 1];
    let changed = false;
    if (b.base === a.base) {
      b.base = pickAvoiding(rand, sub.bases, a.base, next?.base ?? -1);
      changed = true;
    }
    if (b.roof === a.roof) {
      b.roof = pickAvoiding(rand, commonRoofs(sub.roofs), a.roof, next?.roof ?? -1);
      changed = true;
    }
    if (changed) b.height = stackTotal(b.w, b.base, b.mids, b.roof);
  }
  // the cycle wraps: the last building's other neighbour is the
  // first, and the no-repeat rule holds across the seam too
  if (buildings.length > 2) {
    const first = buildings[0];
    const prev = buildings[buildings.length - 2];
    const last = buildings[buildings.length - 1];
    const sub = subsets[subsets.length - 1];
    let changed = false;
    if (last.base === first.base) {
      last.base = pickAvoiding(rand, sub.bases, first.base, prev.base);
      changed = true;
    }
    if (last.roof === first.roof) {
      last.roof = pickAvoiding(rand, commonRoofs(sub.roofs), first.roof, prev.roof);
      changed = true;
    }
    if (changed) last.height = stackTotal(last.w, last.base, last.mids, last.roof);
  }
  return { buildings, opens, segments, width: Math.max(1, x) };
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
/**
 * how wide a variant tile's incoming-edge blend runs, in scene
 * units: wide enough to melt one picture into the next, never so
 * wide it eats the tile — a narrow tile blends over less of itself.
 */
export function tileFadeWidth(tileW: number): number {
  return Math.max(0, Math.min(240, tileW * 0.4));
}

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

export function stepRain(drops: RainDrop[], dt: number, width: number, rand: () => number): void {
  for (const d of drops) {
    d.y += d.speed * dt;
    d.x -= d.speed * 0.18 * dt;
    if (d.y - d.len > SCENE_HEIGHT) {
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
 * a clear or windy night keeps them, and only the city's sky ever
 * dims.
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
 * sines (600 s across, 437 s down) trace a lissajous within ±12
 * units of its corner, so no pixel holds the same glyph long enough
 * to burn in on an OLED, and it never leaves the top-right region.
 * takes elapsed milliseconds; the renderer feeds it every frame, so
 * the drift is continuous and sub-pixel smooth.
 */
export function clockDrift(elapsedMs: number): { x: number; y: number } {
  return {
    x: Math.sin((elapsedMs * Math.PI * 2) / 600_000) * 12,
    y: Math.sin((elapsedMs * Math.PI * 2) / 437_000) * 12,
  };
}

/** a looming shape's fade over its crossing: gone at the edges, full mid-way */
export function fadeAlpha(progress: number): number {
  const p = Math.min(1, Math.max(0, progress));
  if (p <= 0 || p >= 1) return 0;
  return Math.pow(Math.sin(Math.PI * p), 0.7);
}

export interface FireworkSpark {
  x: number;
  y: number;
  /** last frame's position: the spark draws a glowing trail between */
  px: number;
  py: number;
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
    // bursts belong in the open sky: the skyline's bands now top out
    // between y 200 and y 460, so the show plays above them (apex
    // between y 76 and y 259) instead of inside the rooftops
    apex: SCENE_HEIGHT * (0.07 + rand() * 0.17),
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
      const sp = 150 + rand() * 230;
      sparks.push({
        x: fw.x,
        y: fw.apex,
        px: fw.x,
        py: fw.apex,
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
    px: s.x,
    py: s.y,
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
  /** rare visitors wait off-stage; everything else is always active */
  active: boolean;
  /** seconds until a waiting visitor's next crossing */
  wait: number;
  /** every look this sprite owns, built the way the worn one was; a
   *  rare visitor rolls a fresh look for each visit, so an extra art
   *  file in its list is seen on stage, not just loaded */
  arts: SpriteArt[];
  /** which look of the def's art cycle this run currently wears:
   *  the spawner deals looks out so siblings differ (see setScene) */
  artIndex: number;
  /** vertical scatter rolled from the def's yJitter, in scene units */
  yOff: number;
  /** a hovering visitor's pause: seconds left, and whether it paused yet */
  hoverLeft: number;
  hovered: boolean;
}

interface LayerRun {
  def: SceneLayer;
  img: HTMLCanvasElement | HTMLImageElement;
  w: number;
  h: number;
  offset: number;
  /** the art cycle: the base image, then any variants, each sized.
   *  a tile's fade is its own leftmost strip with the alpha ramped
   *  in from clear, precomputed at load: laid over the previous
   *  tile's edge at the seam, it blends the cycle's pictures into
   *  each other instead of meeting at a hard vertical line */
  tiles: {
    img: HTMLCanvasElement | HTMLImageElement;
    w: number;
    fade?: HTMLCanvasElement;
  }[];
  /** a kitbash assembly in place of the strip; null for strip layers */
  kb: KitbashRun | null;
  /** the silhouette is solid (opacity baked in): draw at alpha 1 */
  backed: boolean;
}

/** one part of a precomputed building stack, ready to draw */
interface KitStackPart {
  img: HTMLImageElement;
  /** the part's art file, for sign lookup */
  file: string;
  /** drawn height in scene units (the roof's is height-capped) */
  h: number;
  /** drawn width: the building's width, or the roof's capped width */
  w: number;
  /** horizontal offset inside the building (a capped roof centers) */
  dx: number;
}

/**
 * a building's stack, computed once when the scene lands: the parts
 * with their drawn sizes and the total the builder predicted. a stack
 * is a pure function of its cycle entry, so the frame loop reuses
 * these instead of re-measuring art and re-allocating part lists
 * twice per building per frame.
 */
interface KitStack {
  parts: KitStackPart[];
  total: number;
  /** the tuck each part makes into the one below (index-aligned) */
  overlaps: number[];
}

/** a kitbash layer's runtime state: the rolled cycle plus its parts */
interface KitbashRun {
  cycle: KitbashCycle;
  /** one precomputed stack per cycle building, index-aligned */
  stacks: KitStack[];
  /** how hard the band's depth grade washes over it, 0..1 */
  gradeAmount: number;
  /**
   * the wash color the band melts toward: the haze lightened toward
   * the sky's horizon color, so far planes lift toward the sky
   * instead of sinking to the same dark value as the near plane
   */
  washColor: string | null;
  /** sign text by part file, for the parts that carry a sign face */
  signs: Map<string, KitbashSign>;
  /** ground art for the cycle's open stretches, by file name */
  openArt: Map<string, HTMLImageElement>;
  /** per-building shade gradients, built once and reused per frame */
  shadeGrads: Map<string, CanvasGradient>;
  /** buildings on screen in the last draw, for the holiday dressing */
  visible: { x: number; w: number; top: number }[];
  /**
   * screen spans of front-drawn open water from the last draw: the
   * street pass runs after the layers and paints the near plane's
   * river over them
   */
  waterSpans: { x: number; w: number }[];
}

/** mix an image toward a color on an offscreen canvas (atmospheric depth) */
/** natural size of a sprite image; a tinted canvas only knows its own */
function natSize(img: HTMLImageElement | HTMLCanvasElement): {
  w: number;
  h: number;
} {
  const im = img as HTMLImageElement;
  return { w: im.naturalWidth || img.width, h: im.naturalHeight || img.height };
}

function tinted(
  img: HTMLImageElement | HTMLCanvasElement,
  color: string,
  amount: number,
): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = img instanceof HTMLCanvasElement ? img.width : img.naturalWidth || img.width;
  c.height = img instanceof HTMLCanvasElement ? img.height : img.naturalHeight || img.height;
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

/** how deep a baked backing's feathered edge runs: this fraction of
 *  its smaller dimension, so the fade scales with the part wearing it */
export function backingFeather(w: number, h: number): number {
  return Math.min(w, h) * 0.12;
}

/**
 * a backing's alpha multiplier at `distance` units in from its edge:
 * nothing at the edge itself, full strength at the feather's depth —
 * the profile featherEdges paints and the verification samples. a
 * hard-edged backing steps the backdrop's luma by its whole tint in
 * one pixel; feathered, the same step spreads over the feather and
 * no single pixel moves by more than a whisper.
 */
export function backingEdgeAlpha(distance: number, feather: number): number {
  if (feather <= 0) return 1;
  return Math.min(1, Math.max(0, distance / feather));
}

/**
 * erode a baked backing's top and bottom edges with destination-out
 * gradients in the backingEdgeAlpha profile, so wherever the tile's
 * edge meets the sky it dissolves instead of ending in a step. the
 * sides are deliberately left at full strength: a strip tiles by
 * mirroring, its left and right edges ARE the seams, and eroding
 * them would carve a fade band into the silhouette at every seam —
 * the top and bottom are the only edges that ever meet open sky or
 * the ground line. the erosion reaches only the feather deep, and a
 * strip's silhouette stands well inside that on any real part, so
 * the backing keeps full strength over the art itself.
 */
function featherEdges(c: HTMLCanvasElement): void {
  const ctx = c.getContext('2d');
  if (!ctx || typeof ctx.createLinearGradient !== 'function') return;
  const f = backingFeather(c.width, c.height);
  if (f <= 0) return;
  ctx.save();
  ctx.globalCompositeOperation = 'destination-out';
  const edge = (y0: number, y1: number, ry: number) => {
    const g = ctx.createLinearGradient(0, y0, 0, y1);
    g.addColorStop(0, 'rgba(0, 0, 0, 1)');
    g.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, ry, c.width, f);
  };
  edge(0, f, 0);
  edge(c.height, c.height - f, c.height - f);
  ctx.restore();
}

/**
 * bake a layer's translucency into its silhouette: the art is mixed
 * toward the scene's haze at (1 - opacity) and drawn fully opaque, so
 * a semi-transparent rooftop can never let the stars behind it bleed
 * through — the old engine's stars-over-rooftops bug, closed by
 * construction. the baked edges are feathered (see featherEdges): a
 * solid rectangle the size of the tile still showed its boundary
 * against the gradient sky wherever the art ran thin.
 */
function bakeBacking(
  img: HTMLImageElement | HTMLCanvasElement,
  color: string,
  opacity: number,
): HTMLCanvasElement {
  const out = tinted(img, color, 1 - opacity);
  featherEdges(out);
  return out;
}

const DPR_CAP = DENSITY_STEPS[0];

export class SceneRenderer {
  private journey?: Journey;
  marquee = '';
  banners: Banner[] = [];
  private ctx: CanvasRenderingContext2D | null;
  private raf = 0;
  private last = 0;
  private time = 0;
  private running = false;
  private scene: SceneDef | null = null;
  private layers: LayerRun[] = [];
  private sprites: SpriteRun[] = [];
  private stars: {
    def: NonNullable<SceneDef['stars']>[number];
    stars: Star[];
    offset: number;
  }[] = [];
  private rand: () => number = seededRandom(1);
  private weather: SaverWeather | null = null;
  private holiday: HolidayId | null = null;
  private rain: RainDrop[] = [];
  private snow: SnowFlake[] = [];
  private snowCount = 0;
  private mist: MistBand[] = [];
  private fireworks: Firework[] = [];
  /** open-water gradients by band depth, built once (L4) */
  private waterGrads = new Map<number, CanvasGradient>();
  /**
   * one reusable scratch canvas for silhouette-masked washes:
   * grows to the biggest box asked for and never shrinks, and the
   * caller clears it per use — a frame allocates nothing
   */
  private scratch: HTMLCanvasElement | null = null;
  /** the street's scroll, in scene units (city scenes) */
  private streetOffset = 0;
  /** the street's furniture, sized and phased when the scene lands */
  private streetProps: {
    img: HTMLImageElement;
    w: number;
    h: number;
    every: number;
    phase: number;
  }[] = [];
  /** a fog bank woven between the far and mid planes (windy city) */
  private fogBank: MistBand[] = [];
  private fireworkWait = 2;
  /** the ?ssfps=1 readout's probe; null (the default) costs nothing */
  probe: FrameProbe | null = null;
  /** the cadence and the density ladder (frame-stats.ts) */
  readonly pacer = new FramePacer(() => this.applyDensity());
  private onVisibility = () => {
    if (document.hidden) this.pause();
    else if (this.running) this.resume();
  };

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext('2d');
  }

  setScene(scene: SceneDef, images: Map<string, HTMLImageElement>, seed = 7) {
    this.scene = scene;
    if (this.ctx) this.journey = new Journey(this.ctx, images, seed);
    if (this.journey) this.journey.probe = this.probe;
    const rand = seededRandom(seed * 1000 + scene.id.length * 131);
    this.rand = rand;
    this.streetOffset = 0;
    // the sky as it stands when the saver opens: baked backings and
    // band washes key off it, so they agree with the backdrop the
    // scene actually opens against, dawn and dusk included
    const now = new Date();
    const skyNow = skyAt(scene, now.getHours() + now.getMinutes() / 60);
    this.layers = scene.layers.flatMap((def): LayerRun[] => {
      const grade = layerGrade(scene, def);
      const opacity = def.opacity ?? 1;
      // a graded, translucent strip gets its silhouette baked solid:
      // the opacity moves into the art's color, so stars can never
      // bleed through a rooftop again. the bake target is the backdrop
      // the strip composites against: a hand-tinted strip sits against
      // the sky, so the sky's horizon color at this hour is its
      // honest backing (the fixed haze read as blue slabs against a
      // dawn or dusk sky, and stacked a second tint over the first);
      // an untinted strip was graded toward the haze, so the haze is
      // its backing.
      const finish = (raw: HTMLImageElement): HTMLCanvasElement | HTMLImageElement => {
        let out: HTMLImageElement | HTMLCanvasElement = raw;
        if (grade && grade.amount > 0) out = tinted(raw, grade.color, grade.amount);
        if (def.depth !== undefined && opacity < 1) {
          const bakeColor = def.tint
            ? (skyNow?.to ?? scene.background)
            : (scene.haze ?? scene.background);
          out = bakeBacking(out, bakeColor, opacity);
        }
        return out;
      };
      if (def.kitbash) {
        // assemble the skyline from parts; a missing pool drops the
        // layer rather than breaking the scene
        const pool = (files: string[]) =>
          files.flatMap((f) => {
            const img = images.get(f);
            return img ? [{ file: f, img }] : [];
          });
        const bases = pool(def.kitbash.bases);
        const mids = pool(def.kitbash.mids);
        const roofs = pool(def.kitbash.roofs);
        if (!bases.length || !mids.length || !roofs.length) return [];
        // width caps by part file: the builder and the stack cache
        // both measure through sizeOf, so a capped roof rolls and
        // draws at exactly the same size
        const roofFrac = new Map((def.kitbash.roofWidths ?? []).map((r) => [r.file, r.frac]));
        const sizeOf = (
          part: { file: string; img: HTMLImageElement },
          roof: boolean,
        ): KitPartSize => {
          const s = natSize(part.img);
          const frac = roof ? roofFrac.get(part.file) : undefined;
          return frac !== undefined ? { ...s, capFrac: frac } : s;
        };
        const sizes = (list: { file: string; img: HTMLImageElement }[], capped = false) =>
          list.map((p) => sizeOf(p, capped));
        // the manifest names signature parts by file; the builder
        // wants pool indices — translate here, where the pools are
        const sigIdx = (
          files: string[] | undefined,
          pool: { file: string }[],
        ): Set<number> | undefined => {
          if (!files?.length) return undefined;
          const set = new Set<number>();
          for (const f of files) {
            const i = pool.findIndex((p) => p.file === f);
            if (i >= 0) set.add(i);
          }
          return set.size ? set : undefined;
        };
        const sigBases = sigIdx(def.kitbash.signature?.bases, bases);
        const sigMids = sigIdx(def.kitbash.signature?.mids, mids);
        const sigRoofs = sigIdx(def.kitbash.signature?.roofs, roofs);
        const rareRoofs = sigIdx(def.kitbash.rareRoofs, roofs);
        // districts translate the same way: their themed sub-pools
        // become index subsets of this plane's pools, so a district
        // only ever rolls parts the plane actually carries
        const idxSubset = (
          files: string[] | undefined,
          pool: { file: string }[],
        ): number[] | undefined => {
          if (!files?.length) return undefined;
          const idx: number[] = [];
          for (const f of files) {
            const i = pool.findIndex((p) => p.file === f);
            if (i >= 0) idx.push(i);
          }
          return idx.length ? idx : undefined;
        };
        const districtOpts: KitDistrictOpt[] = (def.kitbash.districts ?? []).map((d) => {
          const o: KitDistrictOpt = {
            name: d.name,
            minLength: d.minLength,
            maxLength: d.maxLength,
          };
          const db = idxSubset(d.bases, bases);
          if (db) o.bases = db;
          const dm = idxSubset(d.mids, mids);
          if (dm) o.mids = dm;
          const dr = idxSubset(d.roofs, roofs);
          if (dr) o.roofs = dr;
          if (d.heightScale !== undefined) o.heightScale = d.heightScale;
          if (d.strip) o.strip = d.strip;
          if (d.gap) o.gap = d.gap;
          return o;
        });
        const openArt = new Map<string, HTMLImageElement>();
        for (const d of def.kitbash.districts ?? []) {
          for (const f of [d.strip, d.gap?.art, d.gap?.artAlt, d.gap?.backArt]) {
            const img = f ? images.get(f) : undefined;
            if (f && img) openArt.set(f, img);
          }
        }
        const cycle = buildKitbashCycle(
          { bases: sizes(bases), mids: sizes(mids), roofs: sizes(roofs, true) },
          {
            minWidth: def.kitbash.minWidth,
            maxWidth: def.kitbash.maxWidth,
            targetHeight: def.height,
            maxHeight: def.kitbash.maxHeight,
            ...(sigBases || sigMids || sigRoofs
              ? {
                  signature: {
                    ...(sigBases ? { bases: sigBases } : {}),
                    ...(sigMids ? { mids: sigMids } : {}),
                    ...(sigRoofs ? { roofs: sigRoofs } : {}),
                  },
                }
              : {}),
            ...(rareRoofs ? { rareRoofs } : {}),
            ...(districtOpts.length ? { districts: districtOpts } : {}),
            cycleMin: def.kitbash.cycleMin,
            minGapSegments: def.kitbash.minGapSegments,
          },
          rand,
        );
        // precompute every building's stack once: the frame loop
        // draws from these, never re-measuring art per frame
        const stacks: KitStack[] = cycle.buildings.map((b) => {
          const entries = [
            { part: bases[b.base], roof: false },
            ...b.mids.map((m) => ({ part: mids[m], roof: false })),
            { part: roofs[b.roof], roof: true },
          ];
          const parts: KitStackPart[] = entries.map((e) => {
            const ns = sizeOf(e.part, e.roof);
            const h = kitPartHeight(ns, b.w, e.roof);
            // a height-capped roof narrows with its height and
            // centers on the stack, like a structure set on the roof;
            // its width is clamped to the front it sits on
            const pw = e.roof ? kitRoofDrawWidth(ns, b.w) : b.w;
            return {
              img: e.part.img,
              file: e.part.file,
              h,
              w: pw,
              dx: e.roof ? (b.w - pw) / 2 : 0,
            };
          });
          return {
            parts,
            total: kitStackTotal(parts.map((p) => p.h)),
            overlaps: parts.map((p, i) => (i === 0 ? 0 : p.h * KIT_TUCK)),
          };
        });
        const kb: KitbashRun = {
          cycle,
          stacks,
          gradeAmount: grade?.amount ?? 0,
          washColor:
            grade && grade.amount > 0
              ? mixHex(grade.color, skyNow?.to ?? scene.background, 0.45)
              : null,
          signs: new Map((def.kitbash.signs ?? []).map((s) => [s.file, s])),
          openArt,
          shadeGrads: new Map(),
          visible: [],
          waterSpans: [],
        };
        return [
          {
            def,
            img: bases[0].img,
            w: cycle.width,
            h: def.height,
            offset: startOffset(rand, cycle.width),
            tiles: [],
            kb,
            backed: true,
          },
        ];
      }
      const img = images.get(def.image);
      if (!img) return [];
      const { w, h } = layerSize(img, def.height);
      const drawn = finish(img);
      // a variant cycle's seam blend, precomputed per tile: the
      // tile's leftmost strip with its alpha ramped in from clear,
      // so at draw time it can melt over the previous tile's edge
      const makeFade = (
        c: HTMLCanvasElement | HTMLImageElement,
        drawnW: number,
      ): HTMLCanvasElement | undefined => {
        const fw = tileFadeWidth(drawnW);
        if (fw <= 0) return undefined;
        const ns = natSize(c);
        if (ns.w <= 0 || ns.h <= 0) return undefined;
        const srcW = Math.max(1, Math.round((ns.w * fw) / drawnW));
        const out = document.createElement('canvas');
        out.width = srcW;
        out.height = ns.h;
        const octx = out.getContext('2d');
        if (!octx || typeof octx.createLinearGradient !== 'function') return undefined;
        octx.drawImage(c, 0, 0, srcW, ns.h, 0, 0, srcW, ns.h);
        octx.globalCompositeOperation = 'destination-in';
        const g = octx.createLinearGradient(0, 0, srcW, 0);
        g.addColorStop(0, 'rgba(0,0,0,0)');
        g.addColorStop(1, 'rgba(0,0,0,1)');
        octx.fillStyle = g;
        octx.fillRect(0, 0, srcW, ns.h);
        return out;
      };
      const tiles: LayerRun['tiles'] = [{ img: drawn, w }];
      for (const v of def.variants ?? []) {
        const vimg = images.get(v);
        if (!vimg) continue;
        tiles.push({ img: finish(vimg), w: layerSize(vimg, def.height).w });
      }
      if (tiles.length > 1) {
        for (const t of tiles) t.fade = makeFade(t.img, t.w);
      }
      return [
        {
          def,
          img: drawn,
          w,
          h,
          offset: startOffset(rand, w),
          tiles,
          kb: null,
          backed: def.depth !== undefined && opacity < 1,
        },
      ];
    });
    // the street's furniture, sized once: each piece stands every
    // `every` units of street, phased by its place in the list so
    // the pieces never line up in a row of their own
    this.streetProps = (scene.street?.props ?? []).flatMap((p, i) => {
      const img = images.get(p.file);
      if (!img) return [];
      const ns = natSize(img);
      return [
        {
          img,
          w: p.width,
          h: ns.w > 0 ? (p.width * ns.h) / ns.w : p.width,
          every: p.every,
          phase: ((i * 0.381966) % 1) * p.every,
        },
      ];
    });
    // a sprite that only visits on a holiday sits the rest of the
    // year out entirely: it is not in this scene's cast at all
    const cast = scene.sprites.filter((def) => !def.holiday || def.holiday === this.holiday);
    let heroOrdinal = 0;
    // art files already on screen across the whole cast: two defs
    // can be one species wearing each other's looks (the jelly
    // colourways), and a look dealt twice reads as a clone whoever
    // dealt it
    const wornLooks = new Set<string>();
    this.sprites = cast.flatMap((def) => {
      // per-instance variety: the art and the tint cycle by instance,
      // so a lane of traffic or a school is a mix, not clones
      const artCycle = [def.image, ...(def.images ?? [])];
      const runs: SpriteRun[] = [];
      const inUse = new Set<number>();
      for (let i = 0; i < Math.max(1, def.count); i++) {
        // a creature's depth tint bakes into its art — the def's own
        // tint, or the palette entry for this instance, or its depth
        // plane's grade against the scene haze; the ringed planet
        // keeps its raw art, its split passes work in its colors
        const grade = spriteGrade(scene, def);
        const tintColor = def.tints?.length
          ? def.tints[i % def.tints.length]
          : (grade?.color ?? def.tint);
        const tintAmount = def.tints?.length || def.tint ? def.tintAmount : grade?.amount;
        // one look of this instance: the art at cycle place k, tint
        // baked, with the underside and ring split that belong to it
        const buildArt = (k: number): SpriteArt | null => {
          const img = images.get(artCycle[k % artCycle.length]);
          if (!img) return null;
          let drawn: HTMLImageElement | HTMLCanvasElement =
            tintColor && tintAmount ? tinted(img, tintColor, tintAmount) : img;
          // per-instance jitter: a seeded warm/cool bake on top, so
          // two instances of one sprite never read as clones
          if (def.jitter) {
            const jt = jitterTint(rand);
            if (jt) drawn = tinted(drawn, jt, def.jitter * (0.06 + rand() * 0.1));
          }
          return { img: drawn };
        };
        // looks are dealt, not just cycled: an instance prefers a
        // look no sibling of its def wears, and beyond that a look
        // whose file is not on screen at all yet — two of a species
        // in one frame should read as two individuals
        let pick = pickArtIndex(artCycle.length, inUse, i);
        if (wornLooks.has(artCycle[pick])) {
          for (let k = 0; k < artCycle.length; k++) {
            if (!inUse.has(k) && !wornLooks.has(artCycle[k])) {
              pick = k;
              break;
            }
          }
        }
        inUse.add(pick);
        wornLooks.add(artCycle[pick]);
        const own = buildArt(pick);
        if (!own) continue;
        const hero = def.spawnEveryMax !== undefined;
        // a visitor comes back again and again, so it keeps every look
        // it owns and rolls a fresh one for each visit (see the exit in
        // step); everyone else wears the one look its place names
        let arts = [own];
        if (hero && artCycle.length > 1) {
          arts = artCycle
            .map((_, k) => (k === pick ? own : buildArt(k)))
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
          active: !hero,
          wait: 0,
          arts,
          artIndex: pick,
          yOff: def.yJitter ? (rand() * 2 - 1) * def.yJitter * SCENE_HEIGHT : 0,
          hoverLeft: 0,
          hovered: false,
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
        if (def.jitter) {
          // jitter spreads scale and presence a little further, on
          // top of any variance the def already carries
          run.scaleMul *= jitterScale(rand, def.jitter);
          run.opacityMul *= 1 - rand() * 0.12 * def.jitter;
        }
        runs.push(run);
      }
      return runs;
    });
    this.fireworks = [];
    this.fireworkWait = 1.5 + rand() * 3;
    // weather set before the scene still lands on it
    if (this.weather) this.setWeather(this.weather, this.localWeather);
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
    this.time = 0;
  }

  /**
   * the sky outside, from the server's weather setup (or null when it
   * isn't set up): rebuilds the particle fields for the current scene.
   * only the city has weather.
   */
  private localWeather: LocalWeather | null = null;
  setWeather(mode: SaverWeather | null, report: LocalWeather | null = null) {
    this.localWeather = report;
    this.weather = mode;
    const id = this.scene?.id;
    const width = this.sceneWidth();
    this.rain = mode === 'rain' && id === 'city' ? makeRain(this.rand, 110, width) : [];
    this.mist = mode === 'wind' && id === 'city' ? makeMist(this.rand, 5, width) : [];
    // a windy city also gets a fog bank woven between its far and
    // mid skylines: low, slow, wide banks that drift through the
    // depth planes instead of lying over the whole picture
    this.fogBank =
      mode === 'wind' && id === 'city'
        ? Array.from({ length: 4 }, (_, i) => ({
            x: this.rand() * width,
            y: 690 + i * 52 + this.rand() * 24,
            rx: 300 + this.rand() * 170,
            speed: 24 + this.rand() * 16,
          }))
        : [];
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
    const dpr = this.effectiveDpr();
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
  }

  private effectiveDpr(): number {
    return Math.min(window.devicePixelRatio || 1, DPR_CAP, this.pacer.density);
  }

  /**
   * the pacer gave up a density rung. a screen whose own ratio is
   * already at or under the new rung draws the same pixels as before,
   * so nothing is resized (resizing clears the canvas and every cache)
   */
  private applyDensity() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    const dpr = this.effectiveDpr();
    if (!w || !h) return;
    if (Math.round(w * dpr) === this.canvas.width && Math.round(h * dpr) === this.canvas.height)
      return;
    this.resize();
  }

  /**
   * let every baked bitmap go: the backdrop, the city's sky and
   * caption, the shared glow sprites. on stop, and on every start and
   * resume, since a hidden page can lose its gpu context and the
   * bitmaps with it; they rebake on the next frame.
   */
  private releaseCaches() {
    release(this.backdrop?.image);
    this.backdrop = null;
    this.journey?.releaseCaches();
    clearGlowSprites();
  }

  start() {
    this.running = true;
    document.addEventListener('visibilitychange', this.onVisibility);
    this.resume();
  }

  private loop = (now: number) => {
    if (!this.running) return;
    // a slow device draws every other vsync: an even 30 reads smoother
    // than frames that land 16, 33 and 50 ms apart. the motion is
    // driven by the real time between drawn frames either way
    if (this.pacer.shouldDraw(now)) {
      const dt = Math.min(0.05, (now - this.last) / 1000);
      this.last = now;
      // the script's whole share of the frame, so a stall in step
      // counts as script, not as raster the density could fix
      const t0 = performance.now();
      this.step(dt);
      this.draw();
      this.pacer.drew(performance.now() - t0);
    }
    this.raf = requestAnimationFrame(this.loop);
  };

  /** turn the ?ssfps=1 section probe on (or off with null) */
  setProbe(probe: FrameProbe | null) {
    this.probe = probe;
    if (this.journey) this.journey.probe = probe;
  }

  /** one still frame, for reduced motion */
  renderStill() {
    this.step(0);
    this.draw();
  }

  stop() {
    this.running = false;
    cancelAnimationFrame(this.raf);
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.releaseCaches();
  }

  private pause() {
    cancelAnimationFrame(this.raf);
  }

  private resume() {
    if (!this.scene) return;
    cancelAnimationFrame(this.raf);
    this.releaseCaches();
    this.last = performance.now();
    this.pacer.reset(this.last);
    this.raf = requestAnimationFrame(this.loop);
  }

  private step(dt: number) {
    this.time += dt;
    const sceneW = this.sceneWidth();
    for (const l of this.layers) l.offset += l.def.speed * dt;
    if (this.scene?.street) this.streetOffset += this.scene.street.speed * dt;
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
            // Delay the random pass offscreen so it cannot meet the workshop
            // sleigh. Finish any flight already in view without cutting it off.
            if (sp.def.image === 'sleigh.png') {
              const until = -workshopTime(this.time);
              const travel = (sceneW + w) / Math.max(1, Math.abs(sp.speed));
              if (until > -45 && until < travel + 45) {
                sp.wait = until + 75;
                continue;
              }
            }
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
          // visit is measured and drawn with from the first frame.
          // the roll prefers a look no active sibling wears — and
          // not the look just worn, when another exists
          if (sp.arts.length > 1) {
            const inUse = new Set<number>([sp.artIndex]);
            for (const other of this.sprites) {
              if (other !== sp && other.def === sp.def && other.active) {
                inUse.add(other.artIndex);
              }
            }
            const pick = pickArtIndex(
              sp.arts.length,
              inUse,
              Math.floor(this.rand() * sp.arts.length),
            );
            const art = sp.arts[pick];
            sp.artIndex = pick;
            sp.img = art.img;
          }
        }
        continue;
      }
      if (!sp.placed) {
        sp.x *= sceneW;
        sp.placed = true;
      }
      // convoy sprites advance raw; their spacing is settled below
      if (sp.def.minGap) {
        sp.x += sp.speed * dt;
        continue;
      }
      sp.x = spriteStep(sp.x, sp.speed, dt, w, sceneW);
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
    if (this.rain.length) stepRain(this.rain, dt, sceneW, this.rand);
    if (this.snow.length) stepSnow(this.snow, dt, sceneW, this.rand);
    if (this.mist.length) stepMist(this.mist, dt, sceneW);
    if (this.fogBank.length) stepMist(this.fogBank, dt, sceneW);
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
    const probe = this.probe;
    probe?.begin();
    ctx.setTransform(scale, 0, 0, scale, 0, 0);

    ctx.globalAlpha = 1;
    if (scene.id === 'toybox' && this.journey) {
      drawToybox(ctx, this.journey.art, sceneW, this.time);
      if (scene.clock) this.drawClock(ctx, sceneW);
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      probe?.end();
      return;
    }
    const now = new Date();
    const hour = solarHour(now, scene.id === 'city' ? this.localWeather : null);
    let sky = skyAt(scene, hour);
    // rain greys the city's sky a step toward slate, whatever the hour
    if (sky && scene.id === 'city' && this.weather === 'rain') {
      sky = {
        from: mixHex(sky.from, '#3d4454', 0.35),
        to: mixHex(sky.to, '#59616f', 0.35),
      };
    }
    this.drawBackdrop(ctx, scene.background, sky, sceneW);

    this.drawStars(ctx, sceneW);
    probe?.mark('stars');
    if (scene.id === 'city' && this.journey && !scene.layers.length) {
      this.journey.title = this.marquee;
      this.journey.banners = this.banners;
      this.journey.city(sceneW, this.time, this.holiday, hour, this.weather, this.localWeather);
    }
    if (scene.moon) this.drawMoon(ctx, sceneW);

    // layers in manifest order, far first; every ground layer shares
    // the one bottom baseline so only the tops stagger. after each
    // layer come its fog bands and the sprites that live at its depth
    for (let i = 0; i < this.layers.length; i++) {
      this.drawLayer(ctx, this.layers[i], sceneW);
      for (const fog of scene.fog ?? []) {
        if (fog.after === i) this.drawFog(ctx, fog, sceneW);
      }
      // the wind's fog bank hangs between the far skyline (layer 2)
      // and the mid one: behind the mid buildings, in front of the
      // far ones, so the depth planes breathe against each other
      if (scene.id === 'city' && i === 2 && this.fogBank.length) this.drawFogBank(ctx);
      // the street grounds the last plane: it draws over the near
      // skyline's feet and under the traffic pinned to it
      if (scene.street && i === this.layers.length - 1) {
        this.drawStreet(ctx, sceneW);
        // the near waterfront's river comes over the street: the
        // promenade stands at the water's edge, so the water lies
        // in front of the road here — a dark band with the lamps
        // shimmering on it, and the traffic still rolls over its
        // lower edge
        const kb = this.layers[i].kb;
        if (kb) {
          for (const s of kb.waterSpans) {
            this.drawOpenWater(ctx, s.x, s.w, SCENE_HEIGHT, 40, true);
          }
        }
      }
      for (const sp of this.sprites) {
        if (sp.def.layer === i) this.drawSprite(ctx, sp);
      }
    }
    ctx.globalAlpha = 1;

    // searchlight beams sweep the sky from behind the rooftops
    if (scene.searchlights) this.drawSearchlights(ctx, sceneW);

    // weather that lives in the air and on the street sits at layer
    // depth: wind mist over the skyline, rain sheen on the street
    if (this.mist.length) this.drawMist(ctx);
    if (scene.id === 'city' && this.weather === 'rain') this.drawStreetSheen(ctx, sceneW);

    // the season's dressing on the city: christmas lights strung
    // along the street, a pumpkin-lit window cluster at halloween
    // Journey hangs wreaths directly from each lamp. The old strip uses a
    // different street height and would draw a second cord through the road.
    if (scene.id === 'city' && this.holiday === 'christmas' && scene.layers.length)
      this.drawStringLights(ctx, sceneW);
    if (scene.id === 'city' && this.holiday === 'halloween') {
      this.drawPumpkinWindows(ctx, sceneW);
      this.drawPumpkins(ctx);
    }
    for (const sp of this.sprites) {
      if (sp.def.layer === undefined || sp.def.layer >= this.layers.length) {
        this.drawSprite(ctx, sp);
      }
    }
    // precipitation falls in front of everything but the clock
    if (this.rain.length) this.drawRain(ctx);
    if (this.snow.length) this.drawSnow(ctx);
    if (this.fireworks.length) this.drawFireworks(ctx);
    probe?.mark('layers + weather');
    if (scene.id === 'city') this.journey?.find(sceneW, this.time);
    if (scene.clock) this.drawClock(ctx, sceneW);
    probe?.mark('find + clock');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    probe?.end();
  }

  /**
   * the scene's background and its sky gradient, both opaque and both
   * still between hours: painted once into a canvas the size of this
   * one and blitted, repainted when the canvas or the sky's colours
   * change (a resize, a new scene, dawn and dusk easing the colours).
   * the blit is the same pixels the two fills made.
   */
  private backdrop: { key: string; image: Baked } | null = null;
  private drawBackdrop(
    ctx: CanvasRenderingContext2D,
    background: string,
    sky: { from: string; to: string } | undefined,
    sceneW: number,
  ) {
    const paint = (c: CanvasRenderingContext2D) => {
      c.fillStyle = background;
      c.fillRect(0, 0, sceneW, SCENE_HEIGHT);
      if (sky) {
        const g = c.createLinearGradient(0, 0, 0, SCENE_HEIGHT);
        g.addColorStop(0, sky.from);
        g.addColorStop(1, sky.to);
        c.fillStyle = g;
        c.fillRect(0, 0, sceneW, SCENE_HEIGHT);
      }
    };
    if (!sky) {
      paint(ctx);
      return;
    }
    const { width: W, height: H } = this.canvas;
    const key = `${W}|${H}|${background}|${sky.from}|${sky.to}`;
    if (this.backdrop?.key !== key) {
      const image = bake(W, H, (c) => {
        c.setTransform(H / SCENE_HEIGHT, 0, 0, H / SCENE_HEIGHT, 0, 0);
        paint(c);
      });
      if (!image) {
        paint(ctx);
        return;
      }
      release(this.backdrop?.image);
      this.backdrop = { key, image };
    }
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(this.backdrop.image, 0, 0);
    ctx.restore();
  }

  /**
   * one layer's tiles across the scene. a plain strip mirror-tiles, so
   * a tile's right edge always meets the next tile's right edge: no
   * seam, whatever the art's edges do. a strip with variants cycles
   * its art instead, trading the mirror's symmetry for variety.
   */
  private drawLayer(ctx: CanvasRenderingContext2D, l: LayerRun, sceneW: number) {
    const y = l.def.anchor === 'top' ? 0 : SCENE_HEIGHT - l.h;
    if (l.kb) {
      // a kitbash layer's silhouette is baked solid; it never fades
      ctx.globalAlpha = 1;
      this.drawKitbash(ctx, l, l.kb, sceneW);
      ctx.globalAlpha = 1;
      return;
    }
    ctx.globalAlpha = l.backed ? 1 : (l.def.opacity ?? 1);
    const placements: { x: number; flip: boolean; w: number }[] = [];
    if (l.tiles.length > 1) {
      const ps = variantTiles(
        l.offset,
        l.tiles.map((t) => t.w),
        sceneW,
      );
      ps.forEach((p, i) => {
        const t = l.tiles[p.index];
        // the incoming tile melts in over the outgoing one's edge:
        // its pre-faded left strip goes down first, over the
        // previous tile, then the rest of the tile at full strength
        // source-cropped past the blend. the first placement's left
        // edge is the frame's own edge — its seam partner is off
        // screen — so it keeps its hard edge
        const fw = i > 0 && t.fade ? tileFadeWidth(t.w) : 0;
        if (fw > 0 && t.fade) {
          ctx.drawImage(t.fade, p.x, y, fw, l.h);
          const ns = natSize(t.img);
          if (ns.w > 0 && ns.h > 0) {
            const sx = (ns.w * fw) / t.w;
            ctx.drawImage(t.img, sx, 0, ns.w - sx, ns.h, p.x + fw, y, t.w - fw, l.h);
          } else {
            ctx.drawImage(t.img, p.x, y, t.w, l.h);
          }
        } else {
          ctx.drawImage(t.img, p.x, y, t.w, l.h);
        }
        placements.push({ x: p.x, flip: false, w: t.w });
      });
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

  /**
   * the shared scratch canvas, at least w x h (grows, never
   * shrinks) — but never past the cleaner's own scene bound: the
   * field's width cap, a region's scale and the spin diagonal stack
   * multiplicatively, and an unclamped request from a hostile
   * manifest would ask for a ~20,800² canvas. builtin art never
   * comes near the bound; only the stacked hostile case meets it.
   */
  private scratchFor(w: number, h: number): HTMLCanvasElement {
    if (!this.scratch) this.scratch = document.createElement('canvas');
    const cw = Math.max(1, Math.min(MAX_SCENE_DIM, Math.ceil(w)));
    const ch = Math.max(1, Math.min(MAX_SCENE_DIM, Math.ceil(h)));
    if (this.scratch.width < cw) this.scratch.width = cw;
    if (this.scratch.height < ch) this.scratch.height = ch;
    return this.scratch;
  }

  /**
   * draw an assembled skyline: the open stretches first (a park, the
   * river with its bridge — they sit behind the plane's own fronts,
   * so the bridge emerges from behind the last waterfront block),
   * then the building fronts, each with its own shade. everything is
   * flat frontal — one perspective, depth from the layered planes,
   * the haze and scale alone. the band's depth grade washes over the
   * whole plane afterwards, melting far skylines toward the sky.
   * nothing here is tiled or mirrored — the cycle is a sequence of
   * unique buildings minutes long. stacks come from the cache built
   * when the scene landed; a frame only draws.
   */
  private drawKitbash(ctx: CanvasRenderingContext2D, l: LayerRun, kb: KitbashRun, sceneW: number) {
    const ground = SCENE_HEIGHT;
    const cycleW = kb.cycle.width;
    const off = ((l.offset % cycleW) + cycleW) % cycleW;
    const visible: {
      b: KitBuilding;
      stack: KitStack;
      x: number;
      top: number;
    }[] = [];
    let topEdge = SCENE_HEIGHT;
    for (let rep = -1; rep <= 1; rep++) {
      for (let i = 0; i < kb.cycle.buildings.length; i++) {
        const b = kb.cycle.buildings[i];
        const x = b.x - off + rep * cycleW;
        if (x + b.w < 0 || x > sceneW) continue;
        const stack = kb.stacks[i];
        const top = ground - stack.total;
        if (top < topEdge) topEdge = top;
        visible.push({ b, stack, x, top });
      }
    }
    kb.visible = visible.map((v) => ({ x: v.x, w: v.b.w, top: v.top }));
    kb.waterSpans = [];
    // the open stretches: backdrop, water and ground art at the
    // ground line, under the fronts that flank them
    for (let rep = -1; rep <= 1; rep++) {
      for (const o of kb.cycle.opens) {
        const x = o.x - off + rep * cycleW;
        if (x + o.w < 0 || x > sceneW) continue;
        // the far shore first: low towers standing across the water
        // behind the bridge line, so the gap reads as a river with
        // somewhere on the other side of it
        const back = o.backArt ? kb.openArt.get(o.backArt) : undefined;
        if (back) {
          const ns = natSize(back);
          if (ns.w > 0) {
            const h = (o.w * ns.h) / ns.w;
            ctx.drawImage(back, x, ground - h, o.w, h);
          }
        }
        if (o.water) {
          // a front waterfront's water belongs in front of the
          // street, not under it: the street pass paints it from
          // the recorded spans after the road is down
          if (o.front) kb.waterSpans.push({ x, w: o.w });
          else this.drawOpenWater(ctx, x, o.w, ground);
        }
        const art = o.art ? kb.openArt.get(o.art) : undefined;
        if (art) {
          const ns = natSize(art);
          if (ns.w > 0) {
            const h = (o.w * ns.h) / ns.w;
            ctx.drawImage(art, x, ground - h, o.w, h);
          }
        }
      }
    }
    // the fronts, each with its own shade and temperature. the
    // stack composes on the scratch canvas and the shade and warm
    // washes land on the silhouette itself (source-atop): filled
    // over the building's whole box, the washes showed their
    // rectangle edges against the sky wherever a part's art ran
    // thin — masked to the art, a wash has no edge to show
    for (const { b, stack, x, top } of visible) {
      const { parts, overlaps } = stack;
      const height = ground - top;
      const signs: {
        sign: KitbashSign;
        cx: number;
        cy: number;
        size: number;
        maxW: number;
      }[] = [];
      const localY: number[] = [];
      let y = ground;
      parts.forEach((p, idx) => {
        y -= p.h;
        localY[idx] = y - top;
        const sign = kb.signs.get(p.file);
        if (sign) {
          signs.push({
            sign,
            cx: x + p.dx + p.w / 2,
            cy: y + (sign.y ?? 0.4) * p.h,
            size: (sign.size ?? 0.14) * p.h,
            maxW: p.w * 0.84,
          });
        }
        // the next part up tucks into this one (see kitStackTotal)
        if (idx < parts.length - 1) y += overlaps[idx + 1];
      });
      const scratch = this.scratchFor(b.w, height);
      const sctx = scratch.getContext('2d');
      if (sctx) {
        sctx.clearRect(0, 0, scratch.width, scratch.height);
        parts.forEach((p, idx) => {
          sctx.drawImage(p.img, p.dx, localY[idx], p.w, p.h);
        });
        // per-building shade: a vertical wash, darker when the roll
        // says so. the gradient is a pure function of the building's
        // height and shade, so it is built once per stack and reused
        const shadeA = 0.1 + b.shade * 0.22;
        const gradKey = `${stack.total}|${b.shade.toFixed(3)}`;
        let grad = kb.shadeGrads.get(gradKey);
        if (!grad) {
          grad = sctx.createLinearGradient(0, 0, 0, height);
          grad.addColorStop(0, `rgba(8, 4, 24, ${shadeA * 0.5})`);
          grad.addColorStop(1, `rgba(8, 4, 24, ${shadeA})`);
          kb.shadeGrads.set(gradKey, grad);
        }
        sctx.globalCompositeOperation = 'source-atop';
        sctx.fillStyle = grad;
        sctx.fillRect(0, 0, b.w, height);
        if (Math.abs(b.warm) > 0.45) {
          sctx.globalAlpha = Math.abs(b.warm) * 0.08;
          sctx.fillStyle = b.warm > 0 ? '#ffb37a' : '#7ab8ff';
          sctx.fillRect(0, 0, b.w, height);
          sctx.globalAlpha = 1;
        }
        sctx.globalCompositeOperation = 'source-over';
        ctx.drawImage(scratch, 0, 0, b.w, height, x, top, b.w, height);
      } else {
        parts.forEach((p, idx) => {
          ctx.drawImage(p.img, x + p.dx, top + localY[idx], p.w, p.h);
        });
      }
      // snow caps the front's top edge: a flat bright line where
      // the roof meets the sky, under the same falling snow. on the
      // flat fronts it is the only thing that says snow settled
      // here, so it sits a touch stronger than a whisper
      if (this.snow.length) {
        ctx.fillStyle = 'rgba(240, 244, 255, 0.42)';
        ctx.fillRect(x, top, b.w, 5);
      }
      // signs draw last, over the washes: lit letters should punch
      // through the building's shade like real neon does
      for (const s of signs) this.drawSignText(ctx, s);
    }
    // the depth grade washes the whole band toward the horizon sky.
    // the tops still melt into the haze — a roofline that keeps
    // more of its own light than the front under it reads as a
    // detached slab floating in the sky gap — but the wash arrives
    // from nothing (kitWashStops): starting it at strength drew a
    // hard line at the band's top edge and the band read as a
    // rectangle pasted behind the skyline
    if (kb.washColor && kb.gradeAmount > 0 && visible.length) {
      const grad = ctx.createLinearGradient(0, topEdge, 0, ground);
      for (const s of kitWashStops(kb.gradeAmount)) {
        grad.addColorStop(s.offset, rgba(kb.washColor, s.alpha));
      }
      ctx.fillStyle = grad;
      ctx.fillRect(0, topEdge, sceneW, ground - topEdge);
    }
  }

  /**
   * the bay inside a river gap: a dark water band at the ground with
   * reflected light shimmering on it — short dashes that drift and
   * breathe with time, so the water under the bridge feels wet
   * instead of painted. far and mid gaps draw it in place, behind
   * everything nearer; the near waterfront's band is painted by
   * the street pass instead, over the road, at a shallower depth.
   * the gradient is a pure function of the depth, so it is built
   * once per depth and cached.
   */
  private drawOpenWater(
    ctx: CanvasRenderingContext2D,
    x: number,
    w: number,
    ground: number,
    depth = 54,
    front = false,
  ): void {
    // the front band (the near waterfront painted over the street
    // by the street pass) gets its own darker gradient: at the
    // in-place brightness the span read as a raised purple block
    // against the asphalt either side of it, stepping the road.
    // darker, with the shimmer dimmed, it sits inside the street's
    // own value range under the one continuous curb line.
    const key = front ? -depth : depth;
    let grad = this.waterGrads.get(key);
    if (!grad) {
      grad = ctx.createLinearGradient(0, ground - depth, 0, ground);
      if (front) {
        grad.addColorStop(0, '#1d0f3a');
        grad.addColorStop(1, '#0d0620');
      } else {
        grad.addColorStop(0, '#2a1660');
        grad.addColorStop(1, '#120826');
      }
      this.waterGrads.set(key, grad);
    }
    ctx.fillStyle = grad;
    ctx.fillRect(x, ground - depth, w, depth);
    ctx.fillStyle = 'rgba(196, 168, 255, 1)';
    const shimmer = front ? 0.7 : 1;
    for (let r = 0; r < 3; r++) {
      const y = ground - depth + 9 + r * 15;
      const dash = 17 - r * 3;
      const drift = Math.sin(this.time * 0.7 + r * 1.7) * 6;
      for (let dx = -46 + ((r * 23 + drift) % 46); dx < w; dx += 46) {
        ctx.globalAlpha =
          shimmer * (0.1 + 0.08 * (0.5 + 0.5 * Math.sin(this.time * 1.3 + dx * 0.05 + r * 2.1)));
        ctx.fillRect(x + dx, y, dash, 2);
      }
    }
    ctx.globalAlpha = 1;
  }

  /** a sign's letters: bold, glow-backed, shrunk to fit their face */
  private drawSignText(
    ctx: CanvasRenderingContext2D,
    s: {
      sign: KitbashSign;
      cx: number;
      cy: number;
      size: number;
      maxW: number;
    },
  ) {
    const color = s.sign.color ?? '#ffb37a';
    ctx.save();
    ctx.font = `700 ${s.size}px 'Arial Narrow', system-ui, sans-serif`;
    const wText = ctx.measureText(s.sign.text).width;
    if (wText > s.maxW && wText > 0) {
      ctx.font = `700 ${s.size * (s.maxW / wText)}px 'Arial Narrow', system-ui, sans-serif`;
    }
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.shadowColor = color;
    ctx.shadowBlur = s.size * 0.55;
    ctx.fillStyle = color;
    // twice over: the second pass is what makes the glow read as neon
    ctx.fillText(s.sign.text, s.cx, s.cy);
    ctx.fillText(s.sign.text, s.cx, s.cy);
    ctx.restore();
  }

  /**
   * the street, drawn rather than tiled: a sidewalk with a lit curb,
   * an asphalt band, lamp pools scrolling past, and the near lane's
   * dashes. this replaced the old repeating silhouette strip that
   * read as miniature water towers under the cars.
   */
  private drawStreet(ctx: CanvasRenderingContext2D, sceneW: number) {
    const st = this.scene?.street;
    if (!st) return;
    const y0 = SCENE_HEIGHT - st.height;
    const grad = ctx.createLinearGradient(0, y0, 0, SCENE_HEIGHT);
    grad.addColorStop(0, '#251a3d');
    grad.addColorStop(0.3, '#1a1030');
    grad.addColorStop(1, '#0d0619');
    ctx.fillStyle = grad;
    ctx.fillRect(0, y0, sceneW, st.height);
    // sidewalk and its lit curb edge
    ctx.fillStyle = '#33254f';
    ctx.fillRect(0, y0, sceneW, 12);
    ctx.fillStyle = '#5a488c';
    ctx.fillRect(0, y0 + 12, sceneW, 3);
    // lamp pools drifting past on the sidewalk
    const every = st.lampEvery ?? 300;
    const off = ((this.streetOffset % every) + every) % every;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let x = -off; x < sceneW + every; x += every) {
      const pool = ctx.createRadialGradient(x, y0 + 15, 4, x, y0 + 15, 120);
      pool.addColorStop(0, 'rgba(255, 216, 150, 0.13)');
      pool.addColorStop(1, 'rgba(255, 216, 150, 0)');
      ctx.fillStyle = pool;
      ctx.save();
      ctx.translate(x, y0 + 15);
      ctx.scale(1, 0.32);
      ctx.beginPath();
      ctx.arc(0, 0, 120, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.fillStyle = 'rgba(255, 226, 170, 0.5)';
      ctx.beginPath();
      ctx.arc(x, y0 + 5, 2.2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    // the street's furniture stands on the sidewalk, anchored to
    // the street's own scroll: each piece repeats at its own long
    // interval, phased apart, so the sidewalk reads furnished but
    // never crowded, and a piece never lands on top of another.
    // where the promenade meets the water, the furniture steps
    // aside: a bench standing in the river reads as a bug, not a
    // place
    const waterSpans = this.layers[this.layers.length - 1]?.kb?.waterSpans ?? [];
    for (const p of this.streetProps) {
      const start = (((p.phase - this.streetOffset) % p.every) + p.every) % p.every;
      for (let x = start - p.every; x < sceneW; x += p.every) {
        if (waterSpans.some((s) => x < s.x + s.w && x + p.w > s.x)) continue;
        ctx.drawImage(p.img, x, y0 + 15 - p.h, p.w, p.h);
      }
    }
    // the near lane's dashes, scrolling with the street
    const dashEvery = 90;
    const dashOff = ((this.streetOffset % dashEvery) + dashEvery) % dashEvery;
    ctx.fillStyle = 'rgba(232, 222, 255, 0.12)';
    for (let x = -dashOff; x < sceneW; x += dashEvery) {
      ctx.fillRect(x, SCENE_HEIGHT - 20, 44, 4);
    }
  }

  /** two searchlight beams sweeping the sky from the skyline */
  private drawSearchlights(ctx: CanvasRenderingContext2D, sceneW: number) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    // a beam has to come from somewhere: the fixture sits on a real
    // rooftop, so the origins are the visible kitbash buildings
    // nearest the two classic anchor points, at their own roof
    // height. (the old fixed points floated at 70% of the frame,
    // mid-facade on whatever building happened to be behind them.)
    const tops: { cx: number; top: number }[] = [];
    for (const l of this.layers) {
      if (!l.kb) continue;
      for (const v of l.kb.visible) tops.push({ cx: v.x + v.w / 2, top: v.top });
    }
    const origins: { ox: number; oy: number; base: number }[] = [
      { fx: 0.24, base: -0.22 },
      { fx: 0.68, base: 0.28 },
    ].map(({ fx, base }) => {
      let best: { cx: number; top: number } | null = null;
      for (const t of tops) {
        if (!best || Math.abs(t.cx - fx * sceneW) < Math.abs(best.cx - fx * sceneW)) best = t;
      }
      return best
        ? { ox: best.cx, oy: best.top + 8, base }
        : { ox: fx * sceneW, oy: SCENE_HEIGHT * 0.7, base };
    });
    const moon = this.scene?.moon;
    origins.forEach(({ ox, oy, base }, i) => {
      const ang = base + Math.sin(this.time * 0.13 + i * 2.4) * 0.5;
      let len = 820;
      // a beam that runs into the moon reads as aiming at it — one
      // glowing target in the sky, with the beam's end for a pupil.
      // so a beam whose path passes near the disc stops short of it
      // and fades out in empty sky instead: no endpoint, no disc,
      // nothing for the eye to land on.
      if (moon) {
        const mx = moon.x * sceneW;
        const my = moon.y * SCENE_HEIGHT;
        const dx = Math.sin(ang);
        const dy = -Math.cos(ang);
        const t = (mx - ox) * dx + (my - oy) * dy;
        if (t > 0 && t < len) {
          const dist = Math.hypot(mx - (ox + dx * t), my - (oy + dy * t));
          if (dist < moon.r * 2.1) len = Math.max(280, t - moon.r * 1.7);
        }
      }
      ctx.save();
      ctx.translate(ox, oy);
      ctx.rotate(ang);
      const grad = ctx.createLinearGradient(0, 0, 0, -len);
      grad.addColorStop(0, 'rgba(205, 195, 255, 0.10)');
      grad.addColorStop(0.6, 'rgba(205, 195, 255, 0.04)');
      grad.addColorStop(1, 'rgba(205, 195, 255, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(-40, -len);
      ctx.lineTo(40, -len);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
      // the fixture itself: a small bright housing on the roofline
      const glow = ctx.createRadialGradient(ox, oy, 1, ox, oy, 14);
      glow.addColorStop(0, 'rgba(230, 222, 255, 0.45)');
      glow.addColorStop(1, 'rgba(230, 222, 255, 0)');
      ctx.fillStyle = glow;
      ctx.fillRect(ox - 14, oy - 14, 28, 28);
    });
    ctx.restore();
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

  /** the vinyl moon: a dark glossy record with grooves, glowing a
   *  little — and at halloween the same record pressed in pumpkin
   *  orange. it is drawn before the layers, so the clouds (sprites,
   *  drawn last) always pass in front of it, never behind */
  private drawMoon(ctx: CanvasRenderingContext2D, sceneW: number) {
    const moon = this.scene?.moon;
    if (!moon) return;
    const halloween = this.holiday === 'halloween' && this.scene?.id === 'city';
    const cx = moon.x * sceneW;
    const cy = moon.y * SCENE_HEIGHT;
    const r = moon.r;
    // the halo is a whisper, not a beacon: an earlier pass let the
    // glow out to 2.6 radii at 0.3 alpha and the moon became the
    // brightest object in the sky — a target, not a record
    const glow = ctx.createRadialGradient(cx, cy, r * 0.4, cx, cy, r * 1.9);
    glow.addColorStop(0, halloween ? 'rgba(255, 166, 66, 0.16)' : 'rgba(190, 175, 240, 0.09)');
    glow.addColorStop(1, 'rgba(190, 175, 240, 0)');
    ctx.fillStyle = glow;
    ctx.fillRect(cx - r * 1.9, cy - r * 1.9, r * 3.8, r * 3.8);
    // the disc itself is vinyl, not paper: deep violet at its
    // brightest, darker than the lit windows under it, so it sits
    // in the sky like a record and not like a pale moon with rings
    const disc = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.2, cx, cy, r);
    disc.addColorStop(0, halloween ? '#ffdfae' : '#6a579e');
    disc.addColorStop(0.55, halloween ? '#f7b25e' : '#463476');
    disc.addColorStop(1, halloween ? '#e07f2e' : '#2c1e56');
    ctx.fillStyle = disc;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.clip();
    ctx.strokeStyle = halloween ? 'rgba(146, 64, 16, 0.35)' : 'rgba(18, 8, 44, 0.45)';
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
    sheen.addColorStop(0.5, 'rgba(255, 255, 255, 0.06)');
    sheen.addColorStop(1, 'rgba(255, 255, 255, 0)');
    ctx.fillStyle = sheen;
    ctx.fillRect(cx - r, cy - r, r * 2, r * 2);
    ctx.fillStyle = halloween ? '#5c2d10' : '#241447';
    ctx.beginPath();
    ctx.arc(cx, cy, r * 0.16, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  /** the wind's fog bank: low soft banks between the depth planes */
  private drawFogBank(ctx: CanvasRenderingContext2D) {
    ctx.save();
    for (const b of this.fogBank) {
      ctx.save();
      ctx.translate(b.x, b.y);
      ctx.scale(1, 0.2);
      const g = ctx.createRadialGradient(0, 0, 0, 0, 0, b.rx);
      g.addColorStop(0, 'rgba(168, 148, 224, 0.13)');
      g.addColorStop(1, 'rgba(168, 148, 224, 0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(0, 0, b.rx, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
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

  /**
   * rain on the street: a gloss of reflected light along the bottom,
   * and under every lamp a long vertical streak — the wet asphalt
   * stretching the lamp pools down the street instead of letting
   * them sit as round pools. cheap gradients, no per-pixel work.
   */
  private drawStreetSheen(ctx: CanvasRenderingContext2D, sceneW: number) {
    const g = ctx.createLinearGradient(0, SCENE_HEIGHT - 90, 0, SCENE_HEIGHT);
    g.addColorStop(0, 'rgba(170, 200, 255, 0)');
    g.addColorStop(1, 'rgba(170, 200, 255, 0.09)');
    ctx.fillStyle = g;
    ctx.fillRect(0, SCENE_HEIGHT - 90, sceneW, 90);
    const st = this.scene?.street;
    if (!st) return;
    const every = st.lampEvery ?? 300;
    const off = ((this.streetOffset % every) + every) % every;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let x = -off; x < sceneW + every; x += every) {
      const streak = ctx.createLinearGradient(0, SCENE_HEIGHT - 62, 0, SCENE_HEIGHT);
      streak.addColorStop(0, 'rgba(255, 216, 150, 0)');
      streak.addColorStop(1, 'rgba(255, 216, 150, 0.13)');
      ctx.fillStyle = streak;
      ctx.fillRect(x - 6, SCENE_HEIGHT - 62, 12, 62);
    }
    ctx.restore();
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

  /**
   * christmas along the street: garland swags sagging between the
   * lamps, a wreath on every lamp, and the colored lights strung
   * along the railing — all scrolling with the street, the lights
   * twinkling out of step, so the whole street wears the season.
   */
  private drawStringLights(ctx: CanvasRenderingContext2D, sceneW: number) {
    const st = this.scene?.street;
    if (!st) return;
    const y = SCENE_HEIGHT - st.height + 8;
    const colors = ['#ff5d5d', '#ffd166', '#7bf1a8', '#6ec3ff', '#ff9ff3'];
    const spacing = 46;
    const base0 = -(((this.streetOffset % spacing) + spacing) % spacing);
    ctx.save();
    // the garland itself first, in ordinary paint: a dark green cord
    // sagging from light to light along the railing
    ctx.strokeStyle = 'rgba(26, 74, 44, 0.8)';
    ctx.lineWidth = 3;
    ctx.beginPath();
    for (let x = base0; x < sceneW; x += spacing) {
      ctx.moveTo(x, y);
      ctx.quadraticCurveTo(x + spacing / 2, y + 11, x + spacing, y);
    }
    ctx.stroke();
    // and a wreath hung on every street lamp, at the lamp's own
    // scroll positions: a green ring, three berries, a red bow
    const every = st.lampEvery ?? 300;
    const off = ((this.streetOffset % every) + every) % every;
    for (let x = -off; x < sceneW + every; x += every) {
      const wy = SCENE_HEIGHT - st.height + 5;
      ctx.strokeStyle = 'rgba(30, 88, 48, 0.95)';
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.arc(x, wy, 10, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = '#d23b3b';
      for (const [bx, by] of [
        [-5, -6],
        [5, -6],
        [0, 4],
      ]) {
        ctx.beginPath();
        ctx.arc(x + bx, wy + by, 2.1, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.beginPath();
      ctx.moveTo(x - 4, wy + 11);
      ctx.lineTo(x + 4, wy + 11);
      ctx.lineTo(x, wy + 16);
      ctx.closePath();
      ctx.fill();
    }
    ctx.globalCompositeOperation = 'lighter';
    const base = -(((this.streetOffset % spacing) + spacing) % spacing);
    for (let x = base, k = Math.round(this.streetOffset / spacing); x < sceneW; x += spacing, k++) {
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
   * halloween on the skyline: one cluster of windows on a near
   * building burns pumpkin-orange and flickers like something is
   * home. the building is whichever wide kitbash tower is on screen.
   */
  private drawPumpkinWindows(ctx: CanvasRenderingContext2D, sceneW: number) {
    void sceneW;
    const near = this.layers[this.layers.length - 1];
    const spot = near?.kb?.visible.find((v) => v.w > 150);
    if (!spot) return;
    const bx = spot.x + spot.w * 0.42;
    const by = spot.top + 64;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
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
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /**
   * halloween on the sidewalk: jack-o'-lanterns set out on the near
   * buildings' stoops, a few along the street, their faces flickering
   * like the candle inside is real. they sit on the sidewalk at the
   * near plane's feet, spaced by the buildings themselves.
   */
  private drawPumpkins(ctx: CanvasRenderingContext2D) {
    const st = this.scene?.street;
    const near = this.layers[this.layers.length - 1];
    const vis = near?.kb?.visible ?? [];
    if (!st || !vis.length) return;
    const y = SCENE_HEIGHT - st.height + 17;
    const flicker = 0.8 + 0.2 * Math.sin(this.time * 6.7) * Math.sin(this.time * 2.9 + 1.3);
    // a pumpkin on every other wide stoop, never a row of them
    const spots = vis.filter((v) => v.w > 130);
    ctx.save();
    for (let i = 0; i < spots.length; i += 2) {
      if (i >= 6) break;
      const x = spots[i].x + 18;
      // the candle glow pooling around it
      const g = ctx.createRadialGradient(x, y - 6, 1, x, y - 6, 26);
      g.addColorStop(0, `rgba(255, 140, 40, ${0.22 * flicker})`);
      g.addColorStop(1, 'rgba(255, 140, 40, 0)');
      ctx.fillStyle = g;
      ctx.fillRect(x - 26, y - 32, 52, 40);
      // the pumpkin: a squat ribbed body and a stem
      ctx.fillStyle = '#d96f1e';
      ctx.beginPath();
      ctx.ellipse(x, y - 7, 11, 8.5, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = 'rgba(120, 50, 8, 0.55)';
      ctx.lineWidth = 1.3;
      for (const dx of [-5.5, 5.5]) {
        ctx.beginPath();
        ctx.ellipse(x + dx, y - 7, 4.6, 8.2, 0, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.fillStyle = '#3f6128';
      ctx.fillRect(x - 1.5, y - 17.5, 3, 4.5);
      // the face, lit from inside: two triangle eyes and a grin
      ctx.fillStyle = `rgba(255, 216, 120, ${0.95 * flicker})`;
      for (const dx of [-5, 5]) {
        ctx.beginPath();
        ctx.moveTo(x + dx - 2.4, y - 8.5);
        ctx.lineTo(x + dx + 2.4, y - 8.5);
        ctx.lineTo(x + dx, y - 12);
        ctx.closePath();
        ctx.fill();
      }
      ctx.beginPath();
      ctx.moveTo(x - 6, y - 4.5);
      ctx.lineTo(x - 3, y - 2.2);
      ctx.lineTo(x - 1, y - 4.5);
      ctx.lineTo(x + 1.5, y - 2.2);
      ctx.lineTo(x + 3.5, y - 4.5);
      ctx.lineTo(x + 6, y - 3);
      ctx.lineTo(x + 4, y - 0.8);
      ctx.lineTo(x - 4, y - 0.8);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  /** fireworks: a rising rocket with a glowing trail, then a burst
   *  whose sparks streak and fade — trails and bloom, not dot rings */
  private drawFireworks(ctx: CanvasRenderingContext2D) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (const fw of this.fireworks) {
      if (!fw.burst) {
        const tail = ctx.createLinearGradient(0, fw.y, 0, fw.y + 90);
        tail.addColorStop(0, 'rgba(255, 233, 176, 0.5)');
        tail.addColorStop(1, 'rgba(255, 233, 176, 0)');
        ctx.strokeStyle = tail;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.moveTo(fw.x, fw.y + 90);
        ctx.lineTo(fw.x, fw.y);
        ctx.stroke();
        ctx.shadowColor = '#ffd166';
        ctx.shadowBlur = 12;
        ctx.globalAlpha = 0.95;
        ctx.fillStyle = '#fff3c4';
        ctx.beginPath();
        ctx.arc(fw.x, fw.y, 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.globalAlpha = 1;
      } else {
        // the burst flash, in the first instants after it opens
        const youngest = fw.sparks[0];
        if (youngest && youngest.age < 0.14) {
          const flash = ctx.createRadialGradient(fw.x, fw.apex, 2, fw.x, fw.apex, 130);
          flash.addColorStop(0, `rgba(255, 244, 214, ${0.35 * (1 - youngest.age / 0.14)})`);
          flash.addColorStop(1, 'rgba(255, 244, 214, 0)');
          ctx.fillStyle = flash;
          ctx.beginPath();
          ctx.arc(fw.x, fw.apex, 130, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.lineCap = 'round';
        for (const s of fw.sparks) {
          const n = s.age / s.life;
          if (n >= 1) continue;
          ctx.globalAlpha = (1 - n) * 0.95;
          ctx.strokeStyle = s.color;
          ctx.lineWidth = 2.2;
          ctx.shadowColor = s.color;
          ctx.shadowBlur = 8;
          ctx.beginPath();
          ctx.moveTo(s.px, s.py);
          ctx.lineTo(s.x, s.y);
          ctx.stroke();
          ctx.fillStyle = '#ffffff';
          ctx.beginPath();
          ctx.arc(s.x, s.y, 1.3, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.shadowBlur = 0;
      }
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  private drawSprite(ctx: CanvasRenderingContext2D, sp: SpriteRun) {
    if (!sp.active) return;
    const def = sp.def;
    const w = def.width * sp.scaleMul;
    const { h } = spriteSize(sp.img, w);
    // a windy city sways whatever flies over it (the blimp, in practice)
    const swayMul =
      this.weather === 'wind' && this.scene?.id === 'city' && def.y !== 'ground' ? 1.7 : 1;
    const bob = def.bob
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
    const flip = def.flip && sp.speed > 0;
    const cx = sp.x;
    ctx.save();
    ctx.translate(cx, cy);
    if (flip) ctx.scale(-1, 1);
    ctx.drawImage(sp.img, -w / 2, -h / 2, w, h);
    ctx.restore();
    // the hover cone lives in the world, not in the sprite's own mirror
    if (def.hover && sp.hoverLeft > 0) this.drawHoverCone(ctx, sp, cx, cy, w, h);
    ctx.globalAlpha = 1;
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

  /** the clock's text, formatted once a minute instead of every frame */
  private clockText = '';
  private clockMinute = NaN;
  private drawClock(ctx: CanvasRenderingContext2D, sceneW: number) {
    const now = new Date();
    const minute = now.getHours() * 60 + now.getMinutes();
    if (minute !== this.clockMinute) {
      this.clockMinute = minute;
      this.clockText = now.toLocaleTimeString([], {
        hour: 'numeric',
        minute: '2-digit',
      });
    }
    const text = this.clockText;
    ctx.globalAlpha = 0.55;
    ctx.fillStyle = '#ffffff';
    ctx.font = '300 44px system-ui, sans-serif';
    ctx.textAlign = 'right';
    const drift = clockDrift(this.time * 1000);
    ctx.fillText(text, sceneW - 48 + drift.x, 84 + drift.y);
    ctx.textAlign = 'left';
    ctx.globalAlpha = 1;
  }
}
