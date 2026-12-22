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
import { cockpit } from './cockpit';
import { trenchShadow } from './expeditions';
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

/** the spacing between neighbours in a bait school's ribbon */
export const SCHOOL_SPACING = 42;

/**
 * the full length of a school ribbon: schoolOf fish of the def's
 * width laid along the ribbon at SCHOOL_SPACING. the ribbon wraps
 * and culls by this length, not by one fish's width, so the school
 * never pops in or out half-formed.
 */
export function schoolLength(schoolOf: number, fishWidth: number): number {
  return Math.max(0, schoolOf - 1) * SCHOOL_SPACING + fishWidth;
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
 * wins (the sea and voyage scenes were tuned by hand); otherwise the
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

/**
 * how many deals a field part sits out after each appearance:
 * the pool is dealt like a deck, not a dice cup, so a look never
 * comes straight back around inside its own cluster — the
 * duplicated side-by-side asteroid the v4 voyage shipped with.
 * (a distance rule cannot promise this: at belt density a
 * screenful holds more items than the pool holds looks, so the
 * deck rule is the one that can actually be kept.)
 */
export const FIELD_REPEAT_DEALS = 4;

/** a rectangle in screen space: a hero's drawn footprint */
export interface ScreenRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** a hero's screen footprint at a drawn position: its art scaled
 * to the open's width, centered on the open's height */
export function heroRectAt(
  x: number,
  w: number,
  centerY: number,
  artW: number,
  artH: number,
): ScreenRect {
  const h = artW > 0 ? (w * artH) / artW : 0;
  return { x, y: centerY - h / 2, w, h };
}

/** strict overlap: edges merely touching do not count */
export function rectsOverlap(a: ScreenRect, b: ScreenRect): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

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

/** one cluster in a reef cycle: a part plus an optional scatter
 * satellite tucked against its base */
export interface ReefItem {
  x: number;
  w: number;
  h: number;
  /** index into the parts pool */
  part: number;
  /** index into the scatter pool, -1 for none */
  sat: number;
  /** satellite left edge, relative to the item's x */
  satDx: number;
  /** satellite drawn width (its height follows its aspect) */
  satW: number;
  shade: number;
  warm: number;
  /** the zone light at this item, eased across zone borders */
  light: number;
}

/** one stretch of a reef cycle under one zone ('' when zone-free) */
export interface ReefSegment {
  x: number;
  w: number;
  zone: string;
  /** the zone's light level, -1..1 (the abyss to the shallows) */
  light: number;
}

export interface ReefCycle {
  items: ReefItem[];
  /** open stretches (the wreck's ground, a zone's strip) */
  opens: KitOpenStretch[];
  segments: ReefSegment[];
  /** total cycle width in scene units */
  width: number;
}

/**
 * one zone of a reef layer, pools already resolved to indices. the
 * sea's answer to a city district: a stretch of seabed with its own
 * character — a light level the grade eases toward, a size scale, a
 * density — laid in shuffled passes, never back to back with itself.
 * a zone may open the ground up instead: a strip (a drawn band) or a
 * gap inside it (the wreck's place) rolls no clusters at all.
 */
export interface ReefZoneOpt {
  name: string;
  minLength: number;
  maxLength: number;
  parts?: number[];
  scale?: number;
  light?: number;
  density?: number;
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

/**
 * roll one continuous reef cycle: bottom-anchored clusters packed
 * with a slight overlap (a reef is continuous, not shoulder-to-
 * shoulder fronts), scatter satellites tucked against their bases,
 * zones laid in shuffled passes like districts, with the zone light
 * easing from stretch to stretch so the shallows brighten in and
 * the abyss falls away instead of switching. same discipline as the
 * skyline: seeded rand, neighbour exclusion including across the
 * seam, signature spacing, and the opens cleanup — nothing paints
 * over the wreck's ground.
 */
/**
 * the most clusters one reef cycle may hold: a hard stop behind the
 * cleaner's width floors, so even a caller that bypasses the
 * manifest path with sliver widths terminates — the fill loops
 * check it and the roller refuses past it
 */
export const REEF_ITEM_CAP = 6000;

export function buildReefCycle(
  parts: KitPartSize[],
  scatter: KitPartSize[],
  opts: {
    minWidth: number;
    maxWidth: number;
    signature?: ReadonlySet<number>;
    signatureGap?: number;
    zones?: ReefZoneOpt[];
    /** part indices exempt from the height cap (kelp, meant to tower) */
    tall?: ReadonlySet<number>;
    /** clusters grow no taller than this, in scene units */
    heightCap?: number;
    /** how much seabed to lay out before the cycle repeats */
    cycleMin?: number;
  },
  rand: () => number,
): ReefCycle {
  const items: ReefItem[] = [];
  const opens: KitOpenStretch[] = [];
  const segments: ReefSegment[] = [];
  if (!parts.length) return { items, opens, segments, width: 1 };
  const ALL = allIndices(parts.length);
  const ALL_SCATTER = allIndices(scatter.length);
  const sigGap = opts.signatureGap ?? 2200;
  const lastSig = new Map<number, number>();
  let x = 0;
  let prevPart = -1;
  let prevSat = -1;
  let scale = 1;
  let light = 0;

  const rollCluster = (
    subset: number[],
    targetScale: number,
    targetLight: number,
    density: number,
  ): void => {
    if (items.length >= REEF_ITEM_CAP) return;
    scale += (targetScale - scale) * 0.45;
    light += (targetLight - light) * 0.4;
    let part = pickAvoiding(rand, subset, prevPart, -1);
    if (opts.signature?.has(part)) {
      const last = lastSig.get(part);
      if (last !== undefined && x - last < sigGap) {
        const alt = pickAvoiding(rand, subset, prevPart, part);
        if (!opts.signature.has(alt)) part = alt;
      }
      lastSig.set(part, x);
    }
    const size = parts[part];
    let w = (opts.minWidth + rand() * (opts.maxWidth - opts.minWidth)) * scale;
    let h = size.w > 0 ? (w * size.h) / size.w : 0;
    // the height cap: a cluster may not tower past its band — the
    // width gives back whatever the cap takes, aspect preserved.
    // parts flagged tall (kelp reaching for the light) are exempt;
    // everything else fits the band it stands in
    if (
      opts.heightCap !== undefined &&
      !(opts.tall && opts.tall.has(part)) &&
      h > opts.heightCap &&
      size.h > 0
    ) {
      w = (opts.heightCap * size.w) / size.h;
      h = opts.heightCap;
    }
    let sat = -1;
    let satDx = 0;
    let satW = 0;
    if (scatter.length && rand() < 0.55) {
      sat = pickAvoiding(rand, ALL_SCATTER, prevSat, -1);
      satW = w * (0.3 + rand() * 0.22);
      satDx = rand() < 0.5 ? -satW * 0.35 : w - satW * 0.65;
    }
    items.push({
      x,
      w,
      h,
      part,
      sat,
      satDx,
      satW,
      shade: rand(),
      warm: rand() * 2 - 1,
      light: Math.max(-1, Math.min(1, light)),
    });
    itemPools.push(subset);
    prevPart = part;
    prevSat = sat;
    x += w * (0.8 + rand() * 0.26) + (1 - density) * rand() * 300;
  };

  // the pool subset each item rolled from, parallel to items: the
  // repair passes re-roll from an item's own zone pool, never the
  // whole layer's, so a fix can't deal a wreck-zone cluster a
  // shallows part
  const itemPools: number[][] = [];
  const zones = opts.zones?.length ? opts.zones : null;
  const cycleMin = opts.cycleMin ?? KITBASH_CYCLE_MIN;
  let gapFlip = false;
  if (!zones) {
    while (x < cycleMin && items.length < REEF_ITEM_CAP) rollCluster(ALL, 1, 0, 0.9);
    segments.push({ x: 0, w: x, zone: '', light: 0 });
  } else {
    let lastName = '';
    let guard = 0;
    while (x < cycleMin && guard++ < 60) {
      const order = [...zones];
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
      for (const z of order) {
        const segStart = x;
        const segLen = z.minLength + rand() * (z.maxLength - z.minLength);
        const segEnd = segStart + segLen;
        segments.push({
          x: segStart,
          w: segLen,
          zone: z.name,
          light: z.light ?? 0,
        });
        lastName = z.name;
        if (z.strip) {
          opens.push({ x: segStart, w: segLen, art: z.strip });
          x = segEnd;
          continue;
        }
        const subset = z.parts?.length ? z.parts : ALL;
        const density = z.density ?? 0.85;
        let fillEnd = segEnd;
        let gapStart = -1;
        let gapLen = 0;
        if (z.gap) {
          gapLen = Math.min(
            z.gap.minLength + rand() * (z.gap.maxLength - z.gap.minLength),
            segLen - 300,
          );
          if (gapLen >= 250) {
            // reef clusters are wide: the gap keeps a bank on each
            // side at least one cluster wide, or the cleanup below
            // eats the whole bank and the place loses its flanks
            const slack = segLen - gapLen;
            const minBank = Math.min(opts.minWidth * 1.15, slack / 2);
            const leftBank = Math.max(
              minBank,
              Math.min(slack - minBank, slack * (0.3 + rand() * 0.4)),
            );
            gapStart = segStart + leftBank;
            fillEnd = gapStart;
          } else {
            gapLen = 0;
          }
        }
        while (x < fillEnd && items.length < REEF_ITEM_CAP)
          rollCluster(subset, z.scale ?? 1, z.light ?? 0, density);
        if (gapStart >= 0 && z.gap) {
          const open: KitOpenStretch = { x: gapStart, w: gapLen };
          if (z.gap.art) {
            open.art = gapFlip && z.gap.artAlt ? z.gap.artAlt : z.gap.art;
            if (z.gap.artAlt) gapFlip = !gapFlip;
          }
          if (z.gap.backArt) open.backArt = z.gap.backArt;
          if (z.gap.water) open.water = true;
          if (z.gap.front) open.front = true;
          opens.push(open);
          x = Math.max(x, gapStart + gapLen);
          while (x < segEnd && items.length < REEF_ITEM_CAP)
            rollCluster(subset, z.scale ?? 1, z.light ?? 0, density);
        }
        if (x < segEnd) x = segEnd;
      }
    }
  }
  // no cluster paints over an open stretch: a cluster's own width
  // can carry it past a gap's start, so the overhanging cluster
  // never lands at all — the wreck's ground stays the wreck's
  if (opens.length) {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (opens.some((o) => it.x < o.x + o.w && it.x + it.w > o.x)) {
        items.splice(i, 1);
        itemPools.splice(i, 1);
      }
    }
    // the splice can seat two clusters the rolls kept apart side by
    // side: walk the cycle and re-roll any cluster that now repeats
    // its neighbour, from its own zone's pool, so the no-repeat
    // rule survives the cleanup without breaking the theming
    for (let i = 1; i < items.length; i++) {
      if (items[i].part !== items[i - 1].part) continue;
      const pool = itemPools[i];
      const next = items[i + 1];
      let alt = pickAvoiding(rand, pool, items[i - 1].part, next ? next.part : -1);
      if (opts.signature?.has(alt)) alt = pickAvoiding(rand, pool, alt, items[i - 1].part);
      if (alt !== items[i].part) {
        items[i].part = alt;
        items[i].h = parts[alt].w > 0 ? items[i].w * (parts[alt].h / parts[alt].w) : items[i].h;
      }
    }
  }
  // the seam: the last cluster's other neighbour is the first
  if (items.length > 2) {
    const first = items[0];
    const last = items[items.length - 1];
    if (last.part === first.part) {
      const prev = items[items.length - 2];
      const pool = itemPools[items.length - 1];
      let alt = pickAvoiding(rand, pool, prev.part, first.part);
      if (opts.signature?.has(alt)) alt = pickAvoiding(rand, pool, alt, prev.part);
      if (alt === last.part) alt = pickAvoiding(rand, pool, last.part, -1);
      if (alt !== last.part && alt !== first.part) {
        last.part = alt;
        last.h = parts[alt].w > 0 ? last.w * (parts[alt].h / parts[alt].w) : last.h;
      }
    }
  }
  return { items, opens, segments, width: Math.max(1, x) };
}

/** one object in a field cycle: a part floating at its own height */
export interface FieldItem {
  /** left edge in cycle coords */
  x: number;
  /** center height in scene units, from the top */
  y: number;
  w: number;
  h: number;
  /** index into the parts pool */
  part: number;
  /** tumble rate in radians per second, signed; 0 keeps its bearing */
  spin: number;
  phase: number;
  shade: number;
  warm: number;
  /** the region light at this item, eased across region borders */
  light: number;
  /** the region's character color at this item, eased the same way */
  tint: string | null;
  /** how far the tint has eased in, 0..1 */
  tintAmt: number;
}

/** a field cycle's hero stretch: an open with a height of its own */
export interface FieldOpen extends KitOpenStretch {
  /** the hero's center in scene units, from the top */
  y: number;
  /** blinking lights on the hero, as fractions of its drawn rect */
  beacons: { x: number; y: number; color?: string }[];
}

/** one stretch of a field cycle under one region ('' when region-free) */
export interface FieldSegment {
  x: number;
  w: number;
  region: string;
  /** the region's light level, -1..1 (the deep field to the nebula) */
  light: number;
  /** the region's character color, or null for none */
  tint: string | null;
}

export interface FieldCycle {
  items: FieldItem[];
  /** hero stretches (the giant's, the station's, the black hole's) */
  opens: FieldOpen[];
  segments: FieldSegment[];
  /** total cycle width in scene units */
  width: number;
}

/**
 * one region of a field layer, pools already resolved to indices.
 * the voyage's answer to a city district: a stretch of sky with its
 * own character — a light level and a color the grade eases toward,
 * a density — laid in shuffled passes, never back to back with
 * itself. a region may hold a hero instead of traffic: a gap inside
 * it where no parts roll, just the place, drawn at its own height.
 */
export interface FieldRegionOpt {
  name: string;
  minLength: number;
  maxLength: number;
  parts?: number[];
  scale?: number;
  density?: number;
  light?: number;
  tint?: string;
  gap?: {
    minLength: number;
    maxLength: number;
    art?: string;
    artAlt?: string;
    backArt?: string;
    /** the hero's center, as a fraction of the scene height */
    y?: number;
    beacons?: { x: number; y: number; color?: string }[];
  };
}

/**
 * the most items one field cycle may hold: a hard stop behind the
 * cleaner's width floors, so even a caller that bypasses the
 * manifest path with sliver widths terminates — the fill loops
 * check it and the roller refuses past it
 */
export const FIELD_ITEM_CAP = 4000;

/**
 * roll one continuous field cycle: free-floating parts at rolled
 * heights inside the band, packed loosely (space is mostly empty —
 * the gaps are the point), regions laid in shuffled passes like
 * districts and zones, with the region light and color easing from
 * stretch to stretch so the nebula brightens in and the deep field
 * falls away instead of switching. same discipline as the skyline
 * and the reef: seeded rand, neighbour exclusion including across
 * the seam, signature spacing, and the opens cleanup — nothing
 * drifts over a hero's ground.
 */
export function buildFieldCycle(
  parts: KitPartSize[],
  opts: {
    minWidth: number;
    maxWidth: number;
    /** the band's top and bottom in scene units (centers land inside) */
    bandTop: number;
    bandBottom: number;
    signature?: ReadonlySet<number>;
    signatureGap?: number;
    /** part indices that tumble as they drift */
    spin?: ReadonlySet<number>;
    regions?: FieldRegionOpt[];
    /** how much sky to lay out before the cycle repeats */
    cycleMin?: number;
  },
  rand: () => number,
): FieldCycle {
  const items: FieldItem[] = [];
  const opens: FieldOpen[] = [];
  const segments: FieldSegment[] = [];
  if (!parts.length) return { items, opens, segments, width: 1 };
  const ALL = allIndices(parts.length);
  const sigGap = opts.signatureGap ?? 2200;
  const lastSig = new Map<number, number>();
  /** the last few parts dealt, newest last: the deck's memory */
  const recentDeals: number[] = [];
  const bandMid = (opts.bandTop + opts.bandBottom) / 2;
  let x = 0;
  let prevPart = -1;
  let scale = 1;
  let light = 0;
  let tintAmt = 0;
  let tint: string | null = null;

  const rollItem = (
    subset: number[],
    targetScale: number,
    targetLight: number,
    targetTint: string | null,
    density: number,
  ): void => {
    if (items.length >= FIELD_ITEM_CAP) return;
    scale += (targetScale - scale) * 0.45;
    light += (targetLight - light) * 0.4;
    // the color eases like the light: toward the region's tint when
    // it has one, and back out to nothing when it doesn't — a tint
    // change mid-ease retargets from wherever the mix stands
    if (targetTint === tint) tintAmt += (1 - tintAmt) * 0.4;
    else if (targetTint === null) tintAmt += (0 - tintAmt) * 0.4;
    else if (tintAmt < 0.3) {
      tint = targetTint;
      tintAmt = Math.max(tintAmt, 0.12);
    } else tintAmt += (0 - tintAmt) * 0.4;
    let part = pickAvoiding(rand, subset, prevPart, -1);
    // dealt without replacement: a part still inside its sit-out
    // sits this roll out too when the pool has a fresher
    // candidate (small pools fall back to the roll, so a two-part
    // region never starves)
    if (recentDeals.includes(part)) {
      const fresh = subset.filter((p) => p !== prevPart && !recentDeals.includes(p));
      if (fresh.length) part = fresh[Math.floor(rand() * fresh.length)];
    }
    if (opts.signature?.has(part)) {
      const last = lastSig.get(part);
      if (last !== undefined && x - last < sigGap) {
        const alt = pickAvoiding(rand, subset, prevPart, part);
        if (!opts.signature.has(alt)) part = alt;
      }
      lastSig.set(part, x);
    }
    const size = parts[part];
    // the roll is clamped to the cleaner's own scene bound: the
    // width cap, a region's scale and (at draw time) the spin
    // diagonal stack multiplicatively, and an unclamped roll would
    // hand the scratch canvas a five-figure request — hostile
    // manifests get the bound, builtin rolls never reach it
    const w = Math.min(
      MAX_SCENE_DIM,
      (opts.minWidth + rand() * (opts.maxWidth - opts.minWidth)) * scale,
    );
    const h = size.w > 0 ? Math.min(MAX_SCENE_DIM, (w * size.h) / size.w) : 0;
    // the center lands inside the band with the whole part in it;
    // a part taller than the band centers on the band instead
    const lo = opts.bandTop + h / 2;
    const hi = opts.bandBottom - h / 2;
    const y = hi < lo ? bandMid : lo + rand() * (hi - lo);
    const spin = opts.spin?.has(part) ? (0.12 + rand() * 0.35) * (rand() < 0.5 ? -1 : 1) : 0;
    items.push({
      x,
      y,
      w,
      h,
      part,
      spin,
      phase: rand() * Math.PI * 2,
      shade: rand(),
      warm: rand() * 2 - 1,
      light: Math.max(-1, Math.min(1, light)),
      tint,
      tintAmt: Math.max(0, Math.min(1, tintAmt)),
    });
    itemPools.push(subset);
    prevPart = part;
    recentDeals.push(part);
    if (recentDeals.length > FIELD_REPEAT_DEALS) recentDeals.shift();
    x += w * (0.3 + rand() * 0.45) + (1 - density) * rand() * 520;
  };

  // the pool subset each item rolled from, parallel to items: the
  // repair passes re-roll from an item's own region pool, never the
  // whole layer's, so a fix can't deal a belt item a nebula cloud
  const itemPools: number[][] = [];
  const regions = opts.regions?.length ? opts.regions : null;
  const cycleMin = opts.cycleMin ?? KITBASH_CYCLE_MIN;
  let gapFlip = false;
  if (!regions) {
    while (x < cycleMin && items.length < FIELD_ITEM_CAP) rollItem(ALL, 1, 0, null, 0.7);
    segments.push({ x: 0, w: x, region: '', light: 0, tint: null });
  } else {
    let lastName = '';
    let guard = 0;
    while (x < cycleMin && guard++ < 60) {
      const order = [...regions];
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
      for (const r of order) {
        const segStart = x;
        const segLen = r.minLength + rand() * (r.maxLength - r.minLength);
        const segEnd = segStart + segLen;
        segments.push({
          x: segStart,
          w: segLen,
          region: r.name,
          light: r.light ?? 0,
          tint: r.tint ?? null,
        });
        lastName = r.name;
        const subset = r.parts?.length ? r.parts : ALL;
        const density = r.density ?? 0.7;
        let fillEnd = segEnd;
        let gapStart = -1;
        let gapLen = 0;
        if (r.gap) {
          gapLen = Math.min(
            r.gap.minLength + rand() * (r.gap.maxLength - r.gap.minLength),
            segLen - 300,
          );
          if (gapLen >= 250) {
            // the hero keeps a bank of its region on each side at
            // least one part wide, or the cleanup below eats the
            // whole bank and the place loses its flanks
            const slack = segLen - gapLen;
            const minBank = Math.min(opts.minWidth * 1.15, slack / 2);
            const leftBank = Math.max(
              minBank,
              Math.min(slack - minBank, slack * (0.3 + rand() * 0.4)),
            );
            gapStart = segStart + leftBank;
            fillEnd = gapStart;
          } else {
            gapLen = 0;
          }
        }
        while (x < fillEnd && items.length < FIELD_ITEM_CAP)
          rollItem(subset, r.scale ?? 1, r.light ?? 0, r.tint ?? null, density);
        if (gapStart >= 0 && r.gap) {
          const open: FieldOpen = {
            x: gapStart,
            w: gapLen,
            y: r.gap.y !== undefined ? r.gap.y * SCENE_HEIGHT : bandMid,
            beacons: r.gap.beacons ?? [],
          };
          if (r.gap.art) {
            open.art = gapFlip && r.gap.artAlt ? r.gap.artAlt : r.gap.art;
            if (r.gap.artAlt) gapFlip = !gapFlip;
          }
          if (r.gap.backArt) open.backArt = r.gap.backArt;
          opens.push(open);
          x = Math.max(x, gapStart + gapLen);
          while (x < segEnd && items.length < FIELD_ITEM_CAP)
            rollItem(subset, r.scale ?? 1, r.light ?? 0, r.tint ?? null, density);
        }
        if (x < segEnd) x = segEnd;
      }
    }
  }
  // a repair re-roll, signature-aware in a way a chain of plain
  // pickAvoiding fallbacks is not: each fallback can undo the last
  // one's exclusion and hand back the very part being avoided (the
  // seam repair once dealt the signature galaxy as the only
  // candidate left standing). candidates exclude both neighbours
  // and the part being replaced; non-signature candidates win;
  // wider candidate sets relax one rule at a time, and giving up
  // (returning the current part) beats breaking two rules at once
  const repairPick = (
    pool: number[],
    avoidA: number,
    avoidB: number,
    current: number,
    near?: ReadonlySet<number>,
  ): number => {
    const strict = pool.filter((p) => p !== avoidA && p !== avoidB && p !== current);
    // a repair that re-deals a part already standing inside the
    // sit-out window would rebuild the duplicate the deck rule
    // avoided: parts near the repaired item are passed over
    // first, the same preference order as the signature rule
    const fresh = strict.filter((p) => !near?.has(p));
    const freshNonSig = fresh.filter((p) => !opts.signature?.has(p));
    if (freshNonSig.length) return freshNonSig[Math.floor(rand() * freshNonSig.length)];
    if (fresh.length) return fresh[Math.floor(rand() * fresh.length)];
    const strictNonSig = strict.filter((p) => !opts.signature?.has(p));
    if (strictNonSig.length) return strictNonSig[Math.floor(rand() * strictNonSig.length)];
    if (strict.length) return strict[Math.floor(rand() * strict.length)];
    const loose = pool.filter((p) => p !== avoidA && p !== current && !opts.signature?.has(p));
    if (loose.length) return loose[Math.floor(rand() * loose.length)];
    return current;
  };
  /** the parts standing within an item's sit-out window, counted
   *  in deals either way: a repair at that item passes them over */
  const dealtNear = (idx: number): Set<number> => {
    const near = new Set<number>();
    for (let j = 0; j < items.length; j++) {
      if (j !== idx && Math.abs(j - idx) <= FIELD_REPEAT_DEALS) near.add(items[j].part);
    }
    return near;
  };
  // no part drifts over a hero's stretch: a part's own width can
  // carry it past a gap's start, so the overhanging part never
  // lands at all — the giant's sky stays the giant's
  if (opens.length) {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (opens.some((o) => it.x < o.x + o.w && it.x + it.w > o.x)) {
        items.splice(i, 1);
        itemPools.splice(i, 1);
      }
    }
    // the splice can seat two parts the rolls kept apart side by
    // side: walk the cycle and re-roll any part that now repeats
    // its neighbour, from its own region's pool
    for (let i = 1; i < items.length; i++) {
      if (items[i].part !== items[i - 1].part) continue;
      const pool = itemPools[i];
      const next = items[i + 1];
      const alt = repairPick(
        pool,
        items[i - 1].part,
        next ? next.part : -1,
        items[i].part,
        dealtNear(i),
      );
      if (alt !== items[i].part) {
        const it = items[i];
        it.part = alt;
        it.h = parts[alt].w > 0 ? it.w * (parts[alt].h / parts[alt].w) : it.h;
        const lo = opts.bandTop + it.h / 2;
        const hi = opts.bandBottom - it.h / 2;
        if (hi >= lo) it.y = Math.max(lo, Math.min(hi, it.y));
      }
    }
  }
  // the seam: the last part's other neighbour is the first
  if (items.length > 2) {
    const first = items[0];
    const last = items[items.length - 1];
    if (last.part === first.part) {
      const prev = items[items.length - 2];
      const pool = itemPools[items.length - 1];
      const alt = repairPick(pool, prev.part, first.part, last.part, dealtNear(items.length - 1));
      if (alt !== last.part) {
        last.part = alt;
        last.h = parts[alt].w > 0 ? last.w * (parts[alt].h / parts[alt].w) : last.h;
      }
    }
  }
  return { items, opens, segments, width: Math.max(1, x) };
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
  /** which look of the def's art cycle this run currently wears:
   *  the spawner deals looks out so siblings differ (see setScene) */
  artIndex: number;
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
  /** a kitbash reef assembly in place of the strip; null otherwise */
  reef: ReefRun | null;
  /** a field assembly in place of the strip; null otherwise */
  field: FieldRun | null;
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

/** one reef cluster resolved to its art, ready to draw */
interface ReefDrawItem {
  img: HTMLImageElement;
  /** the scatter satellite's art, when the cluster carries one */
  satImg: HTMLImageElement | null;
  /** the satellite's drawn height, from its aspect at satW */
  satH: number;
  /** kelp: the part sways in slices instead of standing rigid */
  sway: boolean;
}

/** a reef layer's runtime state: the rolled cycle plus its parts */
interface ReefRun {
  cycle: ReefCycle;
  /** one resolved item per cycle cluster, index-aligned */
  items: ReefDrawItem[];
  /** how hard the band's depth grade washes over it, 0..1 */
  gradeAmount: number;
  /** the wash color the band melts toward (see KitbashRun) */
  washColor: string | null;
  /** ground art for the cycle's open stretches, by file name */
  openArt: Map<string, HTMLImageElement>;
  /** bioluminescent specks over the abyss stretches, cycle coords */
  specks: { x: number; y: number; r: number; phase: number }[];
  /** per-item shade gradients, built once and reused per frame */
  shadeGrads: Map<string, CanvasGradient>;
}

/** one field part resolved to its art, ready to draw */
interface FieldDrawItem {
  img: HTMLImageElement;
  /** rendered with 'screen' blending, straight off the black-backed
   *  art: no scratch, no source-atop grading (see FieldDef.additive) */
  additive: boolean;
}

/** a field layer's runtime state: the rolled cycle plus its parts */
interface FieldRun {
  cycle: FieldCycle;
  /** one resolved item per cycle part, index-aligned */
  items: FieldDrawItem[];
  /** how hard the plane's depth grade washes over it, 0..1 */
  gradeAmount: number;
  /** the wash color the plane melts toward (see KitbashRun) */
  washColor: string | null;
  /** hero art for the cycle's open stretches, by file name */
  openArt: Map<string, HTMLImageElement>;
  /** star glints over the deep stretches, cycle coords */
  specks: { x: number; y: number; r: number; phase: number }[];
  /** the band in scene units: the grade wash spans it */
  bandTop: number;
  bandBottom: number;
  /** per-item shade gradients, built once and reused per frame */
  shadeGrads: Map<string, CanvasGradient>;
  /** region-wash and band-wash gradients, likewise cached: the
   *  wash pass used to allocate a gradient per segment per frame */
  washGrads: Map<string, CanvasGradient>;
  /** Box-edge feather masks (destination-out), cached per scratch size.
   *  A graded item's washes tint even the faintest matte haze across the
   *  whole scratch box, so the box boundary itself can print as a faint
   *  rectangle on the sky; the mask eases the outer rim of every composed
   *  item to zero before the blit so no box edge can ever show. */
  featherMasks: Map<number, HTMLCanvasElement>;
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
  /**
   * the heroes' screen footprints, collected as the frame's field
   * layers draw far to near: a nearer field plane reads the list
   * and keeps its parts off the heroes drawn before it (the depth
   * rule). reset at the top of every frame's layer pass.
   */
  private heroRects: ScreenRect[] = [];
  private sprites: SpriteRun[] = [];
  private stars: {
    def: NonNullable<SceneDef['stars']>[number];
    stars: Star[];
    offset: number;
  }[] = [];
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
            reef: null,
            field: null,
            backed: true,
          },
        ];
      }
      if (def.reef) {
        // assemble the reef from parts; a missing pool drops the
        // layer rather than breaking the scene. like the skyline,
        // the parts draw raw and the band's grade wash unifies them
        const pool = (files: string[]) =>
          files.flatMap((f) => {
            const img = images.get(f);
            return img ? [{ file: f, img }] : [];
          });
        const parts = pool(def.reef.parts);
        if (!parts.length) return [];
        const scatterParts = pool(def.reef.scatter ?? []);
        const sizeOf = (p: { img: HTMLImageElement }): KitPartSize => natSize(p.img);
        const idxSubset = (
          files: string[] | undefined,
          poolList: { file: string }[],
        ): number[] | undefined => {
          if (!files?.length) return undefined;
          const idx: number[] = [];
          for (const f of files) {
            const i = poolList.findIndex((p) => p.file === f);
            if (i >= 0) idx.push(i);
          }
          return idx.length ? idx : undefined;
        };
        const sigParts = idxSubset(def.reef.signature, parts);
        const tallParts = idxSubset(def.reef.tall, parts);
        const zoneOpts: ReefZoneOpt[] = (def.reef.zones ?? []).map((z) => {
          const o: ReefZoneOpt = {
            name: z.name,
            minLength: z.minLength,
            maxLength: z.maxLength,
          };
          const zp = idxSubset(z.parts, parts);
          if (zp) o.parts = zp;
          if (z.scale !== undefined) o.scale = z.scale;
          if (z.light !== undefined) o.light = z.light;
          if (z.density !== undefined) o.density = z.density;
          if (z.strip) o.strip = z.strip;
          if (z.gap) o.gap = z.gap;
          return o;
        });
        const openArt = new Map<string, HTMLImageElement>();
        for (const z of def.reef.zones ?? []) {
          for (const f of [z.strip, z.gap?.art, z.gap?.artAlt, z.gap?.backArt]) {
            const img = f ? images.get(f) : undefined;
            if (f && img) openArt.set(f, img);
          }
        }
        const cycle = buildReefCycle(
          parts.map(sizeOf),
          scatterParts.map(sizeOf),
          {
            minWidth: def.reef.minWidth,
            maxWidth: def.reef.maxWidth,
            ...(sigParts ? { signature: new Set(sigParts) } : {}),
            ...(zoneOpts.length ? { zones: zoneOpts } : {}),
            ...(tallParts ? { tall: new Set(tallParts) } : {}),
            // a cluster may rise a third past its band's nominal
            // height, no more (see buildReefCycle's height cap)
            heightCap: def.height * 1.35,
            cycleMin: def.reef.cycleMin,
          },
          rand,
        );
        const swaySet = new Set(def.reef.sway ?? []);
        const items: ReefDrawItem[] = cycle.items.map((it) => {
          const part = parts[it.part];
          const sat = it.sat >= 0 ? scatterParts[it.sat] : undefined;
          const satSize = sat ? natSize(sat.img) : { w: 0, h: 0 };
          return {
            img: part.img,
            satImg: sat ? sat.img : null,
            satH: sat && satSize.w > 0 ? (it.satW * satSize.h) / satSize.w : 0,
            sway: swaySet.has(part.file),
          };
        });
        // the abyss glows faintly: bioluminescent specks hang over
        // the dark stretches, rolled once with the cycle
        const specks: ReefRun['specks'] = [];
        for (const seg of cycle.segments) {
          if (seg.light > -0.6) continue;
          const count = Math.floor(seg.w / 110);
          for (let i = 0; i < count; i++) {
            specks.push({
              x: seg.x + rand() * seg.w,
              y: SCENE_HEIGHT - 60 - rand() * 400,
              r: 1.4 + rand() * 1.8,
              phase: rand() * Math.PI * 2,
            });
          }
        }
        const reef: ReefRun = {
          cycle,
          items,
          gradeAmount: grade?.amount ?? 0,
          washColor:
            grade && grade.amount > 0
              ? mixHex(grade.color, skyNow?.to ?? scene.background, 0.45)
              : null,
          openArt,
          specks,
          shadeGrads: new Map(),
        };
        return [
          {
            def,
            img: parts[0].img,
            w: cycle.width,
            h: def.height,
            offset: startOffset(rand, cycle.width),
            tiles: [],
            kb: null,
            reef,
            field: null,
            backed: true,
          },
        ];
      }
      if (def.field) {
        // assemble the field from parts; a missing pool drops the
        // layer rather than breaking the scene. like the skyline
        // and the reef, the parts draw raw and the plane's grade
        // wash unifies them
        const pool = (files: string[]) =>
          files.flatMap((f) => {
            const img = images.get(f);
            return img ? [{ file: f, img }] : [];
          });
        const parts = pool(def.field.parts);
        if (!parts.length) return [];
        const sizeOf = (p: { img: HTMLImageElement }): KitPartSize => natSize(p.img);
        const idxSubset = (
          files: string[] | undefined,
          poolList: { file: string }[],
        ): number[] | undefined => {
          if (!files?.length) return undefined;
          const idx: number[] = [];
          for (const f of files) {
            const i = poolList.findIndex((p) => p.file === f);
            if (i >= 0) idx.push(i);
          }
          return idx.length ? idx : undefined;
        };
        const sigParts = idxSubset(def.field.signature, parts);
        const spinParts = idxSubset(def.field.spin, parts);
        const addParts = idxSubset(def.field.additive, parts);
        const addSet = addParts ? new Set(addParts) : null;
        const regionOpts: FieldRegionOpt[] = (def.field.regions ?? []).map((r) => {
          const o: FieldRegionOpt = {
            name: r.name,
            minLength: r.minLength,
            maxLength: r.maxLength,
          };
          const rp = idxSubset(r.parts, parts);
          if (rp) o.parts = rp;
          if (r.scale !== undefined) o.scale = r.scale;
          if (r.density !== undefined) o.density = r.density;
          if (r.light !== undefined) o.light = r.light;
          if (r.tint !== undefined) o.tint = r.tint;
          if (r.gap) o.gap = r.gap;
          return o;
        });
        const openArt = new Map<string, HTMLImageElement>();
        for (const r of def.field.regions ?? []) {
          for (const f of [r.gap?.art, r.gap?.artAlt, r.gap?.backArt]) {
            const img = f ? images.get(f) : undefined;
            if (f && img) openArt.set(f, img);
          }
        }
        const bandTop = (def.field.bandTop ?? 0.02) * SCENE_HEIGHT;
        const bandBottom = (def.field.bandBottom ?? 0.98) * SCENE_HEIGHT;
        const cycle = buildFieldCycle(
          parts.map(sizeOf),
          {
            minWidth: def.field.minWidth,
            maxWidth: def.field.maxWidth,
            bandTop,
            bandBottom,
            ...(sigParts ? { signature: new Set(sigParts) } : {}),
            ...(spinParts ? { spin: new Set(spinParts) } : {}),
            ...(regionOpts.length ? { regions: regionOpts } : {}),
            cycleMin: def.field.cycleMin,
          },
          rand,
        );
        const items: FieldDrawItem[] = cycle.items.map((it) => ({
          img: parts[it.part].img,
          additive: addSet?.has(it.part) ?? false,
        }));
        // the deep field glitters faintly: sparse star glints hang
        // over its dark stretches, rolled once with the cycle
        const specks: FieldRun['specks'] = [];
        for (const seg of cycle.segments) {
          if (seg.light > -0.5) continue;
          const count = Math.floor(seg.w / 130);
          for (let i = 0; i < count; i++) {
            specks.push({
              x: seg.x + rand() * seg.w,
              y: 40 + rand() * (SCENE_HEIGHT - 80),
              r: 1.2 + rand() * 1.6,
              phase: rand() * Math.PI * 2,
            });
          }
        }
        const field: FieldRun = {
          cycle,
          items,
          gradeAmount: grade?.amount ?? 0,
          washColor:
            grade && grade.amount > 0
              ? mixHex(grade.color, skyNow?.to ?? scene.background, 0.45)
              : null,
          openArt,
          specks,
          bandTop,
          bandBottom,
          shadeGrads: new Map(),
          washGrads: new Map(),
          featherMasks: new Map(),
        };
        return [
          {
            def,
            img: parts[0].img,
            w: cycle.width,
            h: def.height,
            offset: startOffset(rand, cycle.width),
            tiles: [],
            kb: null,
            reef: null,
            field,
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
          reef: null,
          field: null,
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
      const underCycle = [def.underside, ...(def.undersides ?? [])];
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
            tintColor && tintAmount && !def.ring ? tinted(img, tintColor, tintAmount) : img;
          // per-instance jitter: a seeded warm/cool bake on top, so
          // two instances of one sprite never read as clones
          if (def.jitter && !def.ring) {
            const jt = jitterTint(rand);
            if (jt) drawn = tinted(drawn, jt, def.jitter * (0.06 + rand() * 0.1));
          }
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
          ringParts: own.ringParts,
          active: !hero,
          wait: 0,
          underImg: own.underImg,
          aspect: own.aspect,
          arts,
          artIndex: pick,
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
    this.bubbles = scene.bubbles
      ? Array.from({ length: 26 }, (_, i) => this.newBubble(rand, i, true))
      : [];
    this.meteor = null;
    this.meteorWait = 6 + rand() * 10;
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
  private localWeather: LocalWeather | null = null;
  setWeather(mode: SaverWeather | null, report: LocalWeather | null = null) {
    this.localWeather = report;
    this.weather = mode;
    const id = this.scene?.id;
    const width = this.sceneWidth();
    this.rain =
      mode === 'rain' && (id === 'city' || id === 'sea')
        ? makeRain(this.rand, id === 'city' ? 110 : 70, width)
        : [];
    this.dimples = mode === 'rain' && id === 'sea' ? makeDimples(this.rand, 26) : [];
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
    if (this.scene?.street) this.streetOffset += this.scene.street.speed * dt;
    for (const g of this.stars) g.offset += g.def.speed * dt;
    for (const sp of this.sprites) {
      // a school is one entity: it wraps by the ribbon's full
      // length, not by a single fish's width
      const { w } = sp.def.schoolOf
        ? { w: schoolLength(sp.def.schoolOf, sp.def.width * sp.scaleMul) }
        : spriteSize(sp.img, sp.def.width * sp.scaleMul);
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
        const school = this.sprites.find((r) => r.def.schoolOf !== undefined);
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
          const schoolY = typeof school.def.y === 'number' ? school.def.y : 0.34;
          const target =
            typeof sp.def.y === 'number' ? (schoolY - sp.def.y) * SCENE_HEIGHT : sp.yOff;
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
    if (scene.id === 'voyage' && this.journey) {
      ctx.fillStyle = scene.background;
      ctx.fillRect(0, 0, sceneW, SCENE_HEIGHT);
      cockpit(this.journey, sceneW, this.time, !!scene.clock);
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
    if (this.meteor) this.drawMeteor(ctx);
    if (scene.rays) this.drawRays(ctx, sceneW);
    if (scene.shimmer) this.drawShimmer(ctx, sceneW);

    // layers in manifest order, far first; every ground layer shares
    // the one bottom baseline so only the tops stagger. after each
    // layer come its fog bands and the sprites that live at its depth
    this.heroRects = [];
    for (let i = 0; i < this.layers.length; i++) {
      if (i === 2 && scene.id === 'sea' && this.journey)
        trenchShadow(this.journey, sceneW, this.time);
      this.drawLayer(ctx, this.layers[i], sceneW);
      if ((scene.id === 'sea' && i === 2) || (scene.id === 'voyage' && i === 1))
        this.journey?.landmark(scene.id, sceneW, this.time);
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
      // the far particulate hangs behind everything but the back plane
      if (i === 0 && this.motesFar.length) this.drawMotes(ctx, this.motesFar, false);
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
    probe?.mark('layers + weather');
    this.journey?.find(scene.id, sceneW, this.time);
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
    if (l.reef) {
      ctx.globalAlpha = 1;
      this.drawReef(ctx, l, l.reef, sceneW);
      ctx.globalAlpha = 1;
      return;
    }
    if (l.field) {
      ctx.globalAlpha = 1;
      this.drawField(ctx, l, l.field, sceneW);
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
   * draw an assembled reef: the open stretches first (the wreck's
   * ground — it sits behind the plane's own clusters, so the hull
   * emerges from behind the last coral head), then the clusters,
   * each with its own shade and its zone's light washed over it:
   * the shallows brighten toward pale cyan, the abyss sinks toward
   * black-blue and glows faintly with the specks rolled for it.
   * the band's depth grade washes over the whole plane afterwards,
   * exactly as the skyline's does. nothing is tiled or mirrored —
   * the cycle is a sequence of unique clusters minutes long, and
   * the satellites and specks come from the cache built when the
   * scene landed; a frame only draws.
   */
  private drawReef(ctx: CanvasRenderingContext2D, l: LayerRun, rf: ReefRun, sceneW: number) {
    const ground = SCENE_HEIGHT;
    const cycleW = rf.cycle.width;
    const off = ((l.offset % cycleW) + cycleW) % cycleW;
    for (let rep = -1; rep <= 1; rep++) {
      for (const o of rf.cycle.opens) {
        const x = o.x - off + rep * cycleW;
        if (x + o.w < 0 || x > sceneW) continue;
        const back = o.backArt ? rf.openArt.get(o.backArt) : undefined;
        if (back) {
          const ns = natSize(back);
          if (ns.w > 0) {
            const h = (o.w * ns.h) / ns.w;
            ctx.drawImage(back, x, ground - h, o.w, h);
          }
        }
        if (o.water) this.drawOpenWater(ctx, x, o.w, ground);
        const art = o.art ? rf.openArt.get(o.art) : undefined;
        if (art) {
          const ns = natSize(art);
          if (ns.w > 0) {
            const h = (o.w * ns.h) / ns.w;
            ctx.drawImage(art, x, ground - h, o.w, h);
          }
        }
      }
    }
    let topEdge = SCENE_HEIGHT;
    for (let rep = -1; rep <= 1; rep++) {
      for (let i = 0; i < rf.cycle.items.length; i++) {
        const it = rf.cycle.items[i];
        const d = rf.items[i];
        const x = it.x - off + rep * cycleW;
        const left = x + Math.min(0, it.satDx);
        const right = x + Math.max(it.w, it.satDx + it.satW);
        if (right < 0 || left > sceneW) continue;
        const top = ground - it.h;
        if (top < topEdge) topEdge = top;
        // the cluster composes on the scratch canvas at its full
        // extent — satellite included — and the shade, zone light
        // and warm washes land on the silhouette itself
        // (source-atop). filled over a box, the washes showed
        // rectangle edges against the water wherever the art ran
        // thin; and the box's clip sliced any satellite reaching
        // past it, a severed starfish at every third cluster.
        // masked to the art, neither can happen: there is no box
        const leftOff = Math.min(0, it.satDx);
        const boxW = Math.max(it.w, it.satDx + it.satW) - leftOff;
        const scratch = this.scratchFor(boxW, it.h);
        const sctx = scratch.getContext('2d');
        if (sctx) {
          sctx.clearRect(0, 0, scratch.width, scratch.height);
          // the satellite first: it tucks behind its cluster's base
          if (d.satImg) {
            sctx.drawImage(d.satImg, it.satDx - leftOff, it.h - d.satH, it.satW, d.satH);
          }
          if (d.sway) this.drawSwayPart(sctx, d.img, -leftOff, 0, it.w, it.h);
          else sctx.drawImage(d.img, -leftOff, 0, it.w, it.h);
          sctx.globalCompositeOperation = 'source-atop';
          // per-cluster shade, the skyline's gradient in sea colours
          const shadeA = 0.08 + it.shade * 0.2;
          const gradKey = `${it.h.toFixed(1)}|${it.shade.toFixed(3)}`;
          let grad = rf.shadeGrads.get(gradKey);
          if (!grad) {
            grad = sctx.createLinearGradient(0, 0, 0, it.h);
            grad.addColorStop(0, `rgba(2, 16, 30, ${shadeA * 0.5})`);
            grad.addColorStop(1, `rgba(2, 16, 30, ${shadeA})`);
            rf.shadeGrads.set(gradKey, grad);
          }
          sctx.fillStyle = grad;
          sctx.fillRect(0, 0, boxW, it.h);
          // the zone's light: sunlit water lifts the cluster toward
          // pale cyan, the abyss presses it down toward black-blue
          if (it.light > 0.04) {
            sctx.globalAlpha = it.light * 0.16;
            sctx.fillStyle = '#a8e6ff';
            sctx.fillRect(0, 0, boxW, it.h);
            sctx.globalAlpha = 1;
          } else if (it.light < -0.04) {
            sctx.globalAlpha = -it.light * 0.34;
            sctx.fillStyle = '#010a1e';
            sctx.fillRect(0, 0, boxW, it.h);
            sctx.globalAlpha = 1;
          }
          if (Math.abs(it.warm) > 0.45) {
            sctx.globalAlpha = Math.abs(it.warm) * 0.07;
            sctx.fillStyle = it.warm > 0 ? '#ffd9a0' : '#6fd3c7';
            sctx.fillRect(0, 0, boxW, it.h);
            sctx.globalAlpha = 1;
          }
          sctx.globalCompositeOperation = 'source-over';
          ctx.drawImage(scratch, 0, 0, boxW, it.h, x + leftOff, top, boxW, it.h);
        } else {
          if (d.satImg) {
            ctx.drawImage(d.satImg, x + it.satDx, ground - d.satH, it.satW, d.satH);
          }
          if (d.sway) this.drawSwayPart(ctx, d.img, x, top, it.w, it.h);
          else ctx.drawImage(d.img, x, top, it.w, it.h);
        }
      }
    }
    // the abyss's own light: specks drifting over the dark
    // stretches, breathing on their own phases
    if (rf.specks.length) {
      ctx.save();
      for (let rep = -1; rep <= 1; rep++) {
        for (const s of rf.specks) {
          const sx = s.x - off + rep * cycleW;
          if (sx < -6 || sx > sceneW + 6) continue;
          ctx.globalAlpha = 0.3 + 0.3 * (0.5 + 0.5 * Math.sin(this.time * 0.8 + s.phase));
          ctx.fillStyle = '#8fffdc';
          ctx.beginPath();
          ctx.arc(sx, s.y, s.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.restore();
    }
    if (rf.washColor && rf.gradeAmount > 0 && rf.cycle.items.length) {
      const grad = ctx.createLinearGradient(0, topEdge, 0, ground);
      for (const s of kitWashStops(rf.gradeAmount)) {
        grad.addColorStop(s.offset, rgba(rf.washColor, s.alpha));
      }
      ctx.fillStyle = grad;
      ctx.fillRect(0, topEdge, sceneW, ground - topEdge);
    }
  }

  /**
   * draw one field layer: the voyage's floating cast, rolled at
   * setScene into a cycle of unique parts. the regions lie under
   * everything first — a soft wash of each region's color over its
   * span of backdrop, feathered at both ends, so the nebula itself
   * changes mood as the journey crosses from the violet field to
   * the station's blue to the deep field's dark. then the heroes:
   * the ringed giant, the station with its beacons blinking, the
   * black hole — each drawn at its own height. then the parts,
   * each composed on the scratch canvas with its shade, region
   * light and region color washed over the silhouette itself
   * (source-atop, the reef lesson: washes over a box show as
   * rectangles against thin art). tumbling parts rotate around
   * their own centers as they drift. the plane's depth grade
   * washes over the band last, exactly as the skyline's does.
   * nothing is tiled or mirrored — the cycle is a journey minutes
   * long, and everything a frame draws was rolled when the scene
   * landed.
   */
  private drawField(ctx: CanvasRenderingContext2D, l: LayerRun, fd: FieldRun, sceneW: number) {
    const cycleW = fd.cycle.width;
    const off = ((l.offset % cycleW) + cycleW) % cycleW;
    // the depth rule: heroes on deeper planes own their footprint
    // on every nearer plane. same-layer placement can't promise
    // this — the planes scroll at different speeds, so a near part
    // and a far hero cross no matter how the cycles were rolled —
    // so the near plane simply does not draw a part whose box
    // meets a hero already on the frame. this plane's own heroes
    // join the list only after its parts are drawn: its builder
    // already keeps its parts out of its own opens.
    const occluders = [...this.heroRects];
    const ownHeroes: ScreenRect[] = [];
    // region color washes over the backdrop: one soft tint per
    // region span, feathered at both ends so regions ease into
    // each other instead of switching. the gradient is a pure
    // function of the segment's tint and width, built in segment
    // coordinates once and reused under a translate — the pass
    // used to allocate a fresh gradient per segment per frame
    for (let rep = -1; rep <= 1; rep++) {
      for (const seg of fd.cycle.segments) {
        if (!seg.tint) continue;
        const sx = seg.x - off + rep * cycleW;
        if (sx + seg.w < 0 || sx > sceneW) continue;
        const key = `${seg.tint}|${Math.round(seg.w)}`;
        let grad = fd.washGrads.get(key);
        if (!grad) {
          const fade = Math.min(seg.w * 0.22, 260);
          grad = ctx.createLinearGradient(0, 0, seg.w, 0);
          grad.addColorStop(0, rgba(seg.tint, 0));
          grad.addColorStop(Math.min(0.49, fade / seg.w), rgba(seg.tint, 0.15));
          grad.addColorStop(Math.max(0.51, 1 - fade / seg.w), rgba(seg.tint, 0.15));
          grad.addColorStop(1, rgba(seg.tint, 0));
          fd.washGrads.set(key, grad);
        }
        ctx.save();
        ctx.translate(sx, 0);
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, seg.w, SCENE_HEIGHT);
        ctx.restore();
      }
    }
    // the heroes: a backdrop shore behind the place if it has one,
    // then the place itself at its own height, its beacons blinking
    for (let rep = -1; rep <= 1; rep++) {
      for (const o of fd.cycle.opens) {
        const x = o.x - off + rep * cycleW;
        if (x + o.w < 0 || x > sceneW) continue;
        const back = o.backArt ? fd.openArt.get(o.backArt) : undefined;
        if (back) {
          const ns = natSize(back);
          if (ns.w > 0) {
            const bh = (o.w * ns.h) / ns.w;
            ctx.drawImage(back, x, o.y - bh / 2, o.w, bh);
          }
        }
        const art = o.art ? fd.openArt.get(o.art) : undefined;
        if (art) {
          const ns = natSize(art);
          if (ns.w > 0) {
            const h = (o.w * ns.h) / ns.w;
            ctx.drawImage(art, x, o.y - h / 2, o.w, h);
            ownHeroes.push(heroRectAt(x, o.w, o.y, ns.w, ns.h));
            for (const b of o.beacons) {
              const bx = x + b.x * o.w;
              const by = o.y - h / 2 + b.y * h;
              const a = blinkAlpha(this.time, bx * 0.37 + by * 1.13);
              if (a > 0.15) {
                ctx.save();
                ctx.globalAlpha = a;
                ctx.fillStyle = b.color ?? '#ffd9a0';
                ctx.beginPath();
                ctx.arc(bx, by, 3.2, 0, Math.PI * 2);
                ctx.fill();
                ctx.restore();
              }
            }
          }
        }
      }
    }
    for (let rep = -1; rep <= 1; rep++) {
      for (let i = 0; i < fd.cycle.items.length; i++) {
        const it = fd.cycle.items[i];
        const d = fd.items[i];
        const x = it.x - off + rep * cycleW;
        const spin = it.spin !== 0;
        // the scratch box, clamped to the scene bound like the
        // roll that made the item (see buildFieldCycle): a hostile
        // manifest's stacked multipliers stop here, not at a
        // five-figure canvas
        const diag = Math.min(
          MAX_SCENE_DIM,
          spin ? Math.ceil(Math.hypot(it.w, it.h)) : Math.max(it.w, it.h),
        );
        const cx = x + it.w / 2;
        const boxLeft = cx - diag / 2;
        const boxTop = it.y - diag / 2;
        if (boxLeft + diag < 0 || boxLeft > sceneW) continue;
        if (boxTop + diag < -40 || boxTop > SCENE_HEIGHT + 40) continue;
        // the depth rule, enforced where the planes actually meet
        if (
          occluders.length &&
          occluders.some((r) => rectsOverlap({ x: boxLeft, y: boxTop, w: diag, h: diag }, r))
        ) {
          continue;
        }
        if (d.additive) {
          // a glow on black-backed art: 'screen' drops the black
          // and keeps the light, so the sprite has no rectangle to
          // show. it skips the scratch entirely — the source-atop
          // washes would paint the box back in — and the region's
          // light only breathes its strength
          ctx.save();
          ctx.globalCompositeOperation = 'screen';
          ctx.globalAlpha = Math.max(0.3, Math.min(1, 1 + it.light * 0.45));
          ctx.drawImage(d.img, x, it.y - it.h / 2, it.w, it.h);
          ctx.restore();
          continue;
        }
        // the part composes on the scratch canvas — in a
        // hypot-sized box when it tumbles, so its corners never
        // clip mid-turn — and the shade, region light, region
        // color and warm washes land on the silhouette itself
        // (source-atop), exactly as the reef's do
        const scratch = this.scratchFor(diag, diag);
        const sctx = scratch.getContext('2d');
        if (sctx) {
          sctx.setTransform(1, 0, 0, 1, 0, 0);
          sctx.globalCompositeOperation = 'source-over';
          sctx.globalAlpha = 1;
          sctx.clearRect(0, 0, diag, diag);
          if (spin) {
            sctx.translate(diag / 2, diag / 2);
            sctx.rotate(it.spin * this.time + it.phase);
            sctx.drawImage(d.img, -it.w / 2, -it.h / 2, it.w, it.h);
            sctx.setTransform(1, 0, 0, 1, 0, 0);
          } else {
            sctx.drawImage(d.img, (diag - it.w) / 2, (diag - it.h) / 2, it.w, it.h);
          }
          sctx.globalCompositeOperation = 'source-atop';
          // the cache key carries the size, like the skyline's and
          // the reef's: the gradient spans the item's own diagonal,
          // so a key without it dealt one item's geometry to every
          // other item that shared its shade
          const gradKey = `${diag}|${it.shade.toFixed(3)}`;
          let grad = fd.shadeGrads.get(gradKey);
          if (!grad) {
            grad = sctx.createLinearGradient(0, 0, 0, diag);
            grad.addColorStop(0, `rgba(255,255,255,${(it.shade * 0.16).toFixed(3)})`);
            grad.addColorStop(0.55, 'rgba(0,0,0,0)');
            grad.addColorStop(1, `rgba(0,0,10,${(0.2 + it.shade * 0.2).toFixed(3)})`);
            fd.shadeGrads.set(gradKey, grad);
          }
          sctx.fillStyle = grad;
          sctx.fillRect(0, 0, diag, diag);
          if (it.light > 0.02) {
            sctx.fillStyle = `rgba(190,200,255,${(it.light * 0.3).toFixed(3)})`;
            sctx.fillRect(0, 0, diag, diag);
          } else if (it.light < -0.02) {
            sctx.fillStyle = `rgba(2,2,12,${(-it.light * 0.5).toFixed(3)})`;
            sctx.fillRect(0, 0, diag, diag);
          }
          if (it.tint && it.tintAmt > 0.02) {
            sctx.fillStyle = rgba(it.tint, it.tintAmt * 0.22);
            sctx.fillRect(0, 0, diag, diag);
          }
          if (Math.abs(it.warm) > 0.02) {
            sctx.fillStyle =
              it.warm > 0
                ? `rgba(255,190,120,${(it.warm * 0.07).toFixed(3)})`
                : `rgba(120,160,255,${(-it.warm * 0.07).toFixed(3)})`;
            sctx.fillRect(0, 0, diag, diag);
          }
          // ease the box's outer rim to zero before the blit: the
          // washes above tint even a whisper of matte haze across
          // the whole box, and untapered that tint stops dead at
          // the box boundary and prints a faint rectangle on the
          // sky (a v5 capture caught it around the tumbling debris)
          let mask = fd.featherMasks.get(diag);
          if (!mask) {
            mask = document.createElement('canvas');
            mask.width = diag;
            mask.height = diag;
            const mctx = mask.getContext('2d');
            if (mctx) {
              const g = mctx.createRadialGradient(
                diag / 2,
                diag / 2,
                diag * 0.4,
                diag / 2,
                diag / 2,
                diag * 0.5,
              );
              g.addColorStop(0, 'rgba(0,0,0,0)');
              g.addColorStop(1, 'rgba(0,0,0,1)');
              mctx.fillStyle = g;
              mctx.fillRect(0, 0, diag, diag);
            }
            fd.featherMasks.set(diag, mask);
          }
          sctx.globalCompositeOperation = 'destination-out';
          sctx.drawImage(mask, 0, 0);
          sctx.globalCompositeOperation = 'source-over';
          // blit the composed box with a source rect, exactly as
          // the skyline and the reef blit theirs: the scratch is
          // shared and grow-only, so the whole-canvas form would
          // squash whatever a bigger earlier item left on it into
          // this item's box — the rectangular ghost shards the v4
          // capture caught all over the voyage's field
          ctx.drawImage(scratch, 0, 0, diag, diag, boxLeft, boxTop, diag, diag);
        } else {
          ctx.drawImage(d.img, x, it.y - it.h / 2, it.w, it.h);
        }
      }
    }
    // this plane's heroes now own their footprint for every
    // nearer plane still to draw
    this.heroRects.push(...ownHeroes);
    // the deep field's own light: sparse star glints breathing
    // over its dark stretches
    if (fd.specks.length) {
      ctx.save();
      for (let rep = -1; rep <= 1; rep++) {
        for (const s of fd.specks) {
          const sx = s.x - off + rep * cycleW;
          if (sx < -6 || sx > sceneW + 6) continue;
          ctx.globalAlpha = 0.25 + 0.35 * (0.5 + 0.5 * Math.sin(this.time * 0.9 + s.phase));
          ctx.fillStyle = '#cfe0ff';
          ctx.beginPath();
          ctx.arc(sx, s.y, s.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.restore();
    }
    if (fd.washColor && fd.gradeAmount > 0 && fd.cycle.items.length) {
      // the band wash is fixed for the life of the plane: cache it
      // with the region washes instead of rebuilding it per frame
      const key = `band|${fd.washColor}|${fd.gradeAmount.toFixed(3)}|${fd.bandTop}|${fd.bandBottom}`;
      let grad = fd.washGrads.get(key);
      if (!grad) {
        grad = ctx.createLinearGradient(0, fd.bandTop, 0, fd.bandBottom);
        // the stops ease in from nothing at the top; on this plane
        // the band floats in open space, so the bottom eases back
        // out too — ending the wash at full strength drew a hard
        // line across the backdrop where the band stopped (the
        // bottom bar in the v4 frames). the ground planes keep
        // the full-strength foot: their bands end at the ground.
        for (const s of kitWashStops(fd.gradeAmount)) {
          grad.addColorStop(s.offset * 0.86, rgba(fd.washColor, s.alpha));
        }
        grad.addColorStop(1, rgba(fd.washColor, 0));
        fd.washGrads.set(key, grad);
      }
      ctx.fillStyle = grad;
      ctx.fillRect(0, fd.bandTop, sceneW, fd.bandBottom - fd.bandTop);
    }
  }

  /**
   * a kelp strand, drawn in horizontal slices that bend further
   * toward the tip, so the fronds sway in the current instead of
   * standing rigid. the phase rides the item's cycle position, so
   * neighbouring strands are never in step.
   */
  private drawSwayPart(
    ctx: CanvasRenderingContext2D,
    img: HTMLImageElement,
    x: number,
    y: number,
    w: number,
    h: number,
  ) {
    const { w: iw, h: ih } = natSize(img);
    if (!iw || !ih || h <= 0) return;
    const slices = 8;
    const sh = ih / slices;
    const dh = h / slices;
    for (let i = 0; i < slices; i++) {
      // i = 0 is the frond's tip (the art's top): it travels furthest
      const tipness = 1 - i / slices;
      const bend = Math.sin(this.time * 0.9 + x * 0.013 + tipness * 1.3) * 11 * tipness;
      ctx.drawImage(img, 0, i * sh, iw, sh, x + bend, y + i * dh, w, dh + 0.7);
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

  /** soft shafts of light leaning down through the water */
  /** the bright band where the water meets the light, breathing slowly */
  /**
   * the surface seen from below: a bright band whose lower edge is
   * a slow traveling wave, with light breaking through in soft
   * patches that ride the same wave. the old version painted flat
   * ovals on a rectangular glow — from underneath, the surface is a
   * moving boundary, and it should move like one.
   */
  private drawShimmer(ctx: CanvasRenderingContext2D, sceneW: number) {
    const t = this.time;
    const waveY = (x: number) =>
      64 + Math.sin(x * 0.008 + t * 0.7) * 16 + Math.sin(x * 0.021 - t * 0.45) * 8;
    const grad = ctx.createLinearGradient(0, 0, 0, 170);
    grad.addColorStop(0, 'rgba(190, 240, 255, 0.30)');
    grad.addColorStop(1, 'rgba(190, 240, 255, 0)');
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(sceneW, 0);
    const step = 48;
    for (let x = sceneW; x >= 0; x -= step) ctx.lineTo(x, waveY(x));
    ctx.lineTo(0, waveY(0));
    ctx.closePath();
    ctx.fill();
    // a brighter meniscus line along the wave itself
    ctx.save();
    ctx.strokeStyle = 'rgba(225, 250, 255, 0.20)';
    ctx.lineWidth = 5;
    ctx.beginPath();
    for (let x = 0; x <= sceneW; x += step) {
      const y = waveY(x);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 7; i++) {
      const fx = ((t * (10 + i * 3.1) + i * 0.37 * sceneW * 1.3) % (sceneW + 300)) - 150;
      const fy = waveY(fx) - 26 + (i % 3) * 11;
      const rx = 110 + (i % 3) * 60;
      const g = ctx.createRadialGradient(fx, fy, 0, fx, fy, rx);
      g.addColorStop(0, 'rgba(220, 250, 255, 0.10)');
      g.addColorStop(1, 'rgba(220, 250, 255, 0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.ellipse(fx, fy, rx, rx * 0.13, 0, 0, Math.PI * 2);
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
    if (def.schoolOf) this.drawSchoolRibbon(ctx, sp, w, h, alpha);
    else if (sp.ringParts) this.drawRingedPlanet(ctx, sp.ringParts, w, h);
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
   * a bait school: one entity, schoolOf fish strung along a
   * traveling sine ribbon. each fish rides the wave at its own
   * station, tilts with the wave's slope, and shimmers on its own
   * phase — a living ribbon of silver, not a grid of clones. runs
   * inside the sprite's translated (and possibly flipped) frame, so
   * +x is the direction of travel.
   */
  private drawSchoolRibbon(
    ctx: CanvasRenderingContext2D,
    sp: SpriteRun,
    fw: number,
    fh: number,
    alpha: number,
  ) {
    const n = sp.def.schoolOf ?? 0;
    if (n <= 0) return;
    const t = this.time;
    for (let k = 0; k < n; k++) {
      const along = (k - (n - 1) / 2) * SCHOOL_SPACING;
      const wave = Math.sin(t * 1.7 + k * 0.55) * 13 + Math.sin(t * 0.8 + k * 0.21) * 9;
      const slope = Math.cos(t * 1.7 + k * 0.55) * 0.16;
      const s = 0.85 + (((k * 37) % 10) / 10) * 0.3;
      ctx.save();
      ctx.translate(along, wave);
      ctx.rotate(slope);
      ctx.globalAlpha = alpha * (0.68 + 0.32 * (0.5 + 0.5 * Math.sin(t * 2.6 + k * 1.93)));
      ctx.drawImage(sp.img, (-fw / 2) * s, (-fh / 2) * s, fw * s, fh * s);
      ctx.restore();
    }
    ctx.globalAlpha = alpha;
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
    // the warp is drawn as many thin horizontal bands, not a
    // handful of thick slices: at nine slices the sway stepped
    // sideways by whole pixels between neighbours and the ribbons
    // sheared at every boundary — the sliced-tentacle look the v5
    // sea review flagged. at ~2.5px a band, with the sway sampled
    // at each band's own centre, the step between neighbours stays
    // well under a pixel and the bend reads as one continuous
    // curve at any zoom, while the sway itself is unchanged.
    const slices = Math.max(24, Math.min(160, Math.round(drawnTentH / 2.5)));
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
        drawnTentH / slices + 0.5,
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
