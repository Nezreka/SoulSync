import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { inflateSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';

import { retired } from './retired-scenes.fixture';

/**
 * the asset gate (v5): a sprite whose art runs into its own frame
 * edge draws as a rectangle in the scene — the silhouette becomes
 * the bounding box, and the renderer's source-atop shading paints
 * the box. this suite reads the real PNGs out of
 * static/screensaver and fails on any sprite-class asset whose
 * outer 4px perimeter carries opaque pixels beyond a small
 * tolerance, or whose corners hold an unkeyed background box.
 *
 * full-bleed panorama strips (a layer's image and its variants)
 * are supposed to be opaque to their edges; they are not sprites
 * and are exempt. additive sprites (glows and wisps rendered with
 * 'screen' blending) carry no alpha matte at all: their gate is
 * that their border RGB falls to ~black instead.
 *
 * all three scenes are held to the gate outright. the sea has
 * one grounded exception (below); the city has a family of them,
 * each tied to how the builder provably covers that edge — a
 * kitbash base's bottom is the ground line it stands on (its
 * top corners are gated: the roof above draws centered and
 * narrower, and a stack may carry no mid), a roof's bottom is
 * its footing on the part below, a ground sprite's bottom is
 * the ground line it stands on, a water gap's art is a
 * bottom-weighted silhouette whose mass sits at the waterline.
 * every other city edge is gated like the voyage's. the v5
 * city phase burned the old ratchet baseline (worst: kb-base-27
 * at 63% border-opaque) down to these cited classes.
 */

const ASSET_DIR = resolve(process.cwd(), 'static/screensaver');

/* ------------------------------------------------------------------ */
/* a small PNG reader: enough of the format to recover RGBA pixels   */
/* for the assets this pipeline produces (8/16-bit, palette, gray,   */
/* rgb, with/without alpha; interlaced files are rejected loudly)    */
/* ------------------------------------------------------------------ */

interface PngImage {
  width: number;
  height: number;
  /** RGBA, row-major, one byte per channel */
  data: Uint8Array;
}

function paeth(a: number, b: number, c: number): number {
  const p = a + b - c;
  const pa = Math.abs(p - a);
  const pb = Math.abs(p - b);
  const pc = Math.abs(p - c);
  if (pa <= pb && pa <= pc) return a;
  if (pb <= pc) return b;
  return c;
}

export function decodePng(buf: Buffer): PngImage {
  if (buf.length < 8 || buf.readUInt32BE(0) !== 0x89504e47) throw new Error('not a png');
  let pos = 8;
  let width = 0;
  let height = 0;
  let bitDepth = 8;
  let colorType = 6;
  let interlace = 0;
  let palette: Buffer | null = null;
  let trns: Buffer | null = null;
  const idat: Buffer[] = [];
  while (pos + 12 <= buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString('ascii', pos + 4, pos + 8);
    const data = buf.subarray(pos + 8, pos + 8 + len);
    if (type === 'IHDR') {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      bitDepth = data[8];
      colorType = data[9];
      interlace = data[12];
    } else if (type === 'PLTE') palette = Buffer.from(data);
    else if (type === 'tRNS') trns = Buffer.from(data);
    else if (type === 'IDAT') idat.push(Buffer.from(data));
    else if (type === 'IEND') break;
    pos += 12 + len;
  }
  if (interlace !== 0) throw new Error('interlaced png not supported by the asset gate');
  if (bitDepth !== 8 && bitDepth !== 16) throw new Error(`bit depth ${bitDepth} not supported`);
  const channels =
    colorType === 0 ? 1 : colorType === 2 ? 3 : colorType === 3 ? 1 : colorType === 4 ? 2 : 4;
  const bytesPerPixel = channels * (bitDepth / 8);
  const stride = width * bytesPerPixel;
  const raw = inflateSync(Buffer.concat(idat));
  const recon = new Uint8Array(height * stride);
  let rp = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[rp++];
    const rowOff = y * stride;
    const upOff = rowOff - stride;
    for (let i = 0; i < stride; i++) {
      const v = raw[rp++];
      const left = i >= bytesPerPixel ? recon[rowOff + i - bytesPerPixel] : 0;
      const up = y > 0 ? recon[upOff + i] : 0;
      const upLeft = y > 0 && i >= bytesPerPixel ? recon[upOff + i - bytesPerPixel] : 0;
      let out = v;
      if (filter === 1) out = (v + left) & 0xff;
      else if (filter === 2) out = (v + up) & 0xff;
      else if (filter === 3) out = (v + ((left + up) >> 1)) & 0xff;
      else if (filter === 4) out = (v + paeth(left, up, upLeft)) & 0xff;
      recon[rowOff + i] = out;
    }
  }
  const px = new Uint8Array(width * height * 4);
  const step = bitDepth / 8;
  for (let i = 0; i < width * height; i++) {
    const s = i * bytesPerPixel;
    const d = i * 4;
    if (colorType === 6) {
      px[d] = recon[s];
      px[d + 1] = recon[s + step];
      px[d + 2] = recon[s + 2 * step];
      px[d + 3] = recon[s + 3 * step];
    } else if (colorType === 2) {
      px[d] = recon[s];
      px[d + 1] = recon[s + step];
      px[d + 2] = recon[s + 2 * step];
      px[d + 3] = 255;
    } else if (colorType === 3) {
      const idx = recon[s];
      if (!palette || idx * 3 + 2 >= palette.length) throw new Error('palette index out of range');
      px[d] = palette[idx * 3];
      px[d + 1] = palette[idx * 3 + 1];
      px[d + 2] = palette[idx * 3 + 2];
      px[d + 3] = trns && idx < trns.length ? trns[idx] : 255;
    } else if (colorType === 4) {
      px[d] = px[d + 1] = px[d + 2] = recon[s];
      px[d + 3] = recon[s + step];
    } else {
      px[d] = px[d + 1] = px[d + 2] = recon[s];
      px[d + 3] = 255;
    }
  }
  return { width, height, data: px };
}

/* ------------------------------------------------------------------ */
/* classification: strips are a layer's own image and variants;      */
/* every other art reference in the manifest is a sprite             */
/* ------------------------------------------------------------------ */

function artStrings(node: unknown, out: Set<string>): void {
  if (typeof node === 'string') {
    if (node.endsWith('.png') || node.endsWith('.jpg')) out.add(node);
  } else if (Array.isArray(node)) {
    for (const v of node) artStrings(v, out);
  } else if (node && typeof node === 'object') {
    for (const v of Object.values(node)) artStrings(v, out);
  }
}

interface Classification {
  strips: Set<string>;
  sprites: Set<string>;
  voyageSprites: Set<string>;
  seaSprites: Set<string>;
  groundedSea: Set<string>;
  additive: Set<string>;
  citySprites: Set<string>;
  /** city sprite defs pinned to the ground line (y: 'ground') */
  groundedCity: Set<string>;
  /** city water-gap art: spans its stretch shore to shore */
  spanCity: Set<string>;
  /** city district strip art that is not a span (the park) */
  opensCity: Set<string>;
}

function classify(): Classification {
  const raw = JSON.parse(readFileSync(resolve(ASSET_DIR, 'manifest.json'), 'utf8')) as {
    scenes: Record<string, unknown>[];
  };
  const strips = new Set<string>();
  const sprites = new Set<string>();
  const voyageSprites = new Set<string>();
  const seaSprites = new Set<string>();
  const groundedSea = new Set<string>();
  const additive = new Set<string>();
  const citySprites = new Set<string>();
  const groundedCity = new Set<string>();
  const spanCity = new Set<string>();
  const opensCity = new Set<string>();
  for (const scene of [...raw.scenes, ...retired.map((sc) => ({ ...sc }))] as Record<
    string,
    unknown
  >[]) {
    const sceneArt = new Set<string>();
    artStrings(scene, sceneArt);
    const layers = (scene.layers as Record<string, unknown>[]) ?? [];
    for (const layer of layers) {
      for (const key of ['image', 'variants'] as const) {
        const v = layer[key];
        for (const name of Array.isArray(v) ? v : [v]) {
          if (typeof name === 'string' && name) strips.add(name);
        }
      }
      const field = layer.field as Record<string, unknown> | undefined;
      const add = field?.additive;
      if (Array.isArray(add)) {
        for (const name of add) if (typeof name === 'string') additive.add(name);
      }
      // every art reference inside a reef def — the parts, the
      // scatter satellites, the zone pools, the wreck's gap art —
      // is a grounded seabed piece (see GROUNDED_SEA below)
      if (scene.id === 'sea' && layer.reef) {
        const reefArt = new Set<string>();
        artStrings(layer.reef, reefArt);
        for (const name of reefArt) groundedSea.add(name);
      }
      if (scene.id === 'city') {
        // the kitbash districts carry the city's open stretches:
        // a water gap's art (and its backdrop band) spans the
        // stretch at its full width; a district strip that is
        // not a gap (the park) is an open, not a span
        const kb = layer.kitbash as Record<string, unknown> | undefined;
        const districts = (kb?.districts as Record<string, unknown>[]) ?? [];
        for (const d of districts) {
          const gap = d.gap as Record<string, unknown> | undefined;
          if (gap) {
            for (const key of ['art', 'artAlt', 'backArt'] as const) {
              if (typeof gap[key] === 'string') spanCity.add(gap[key] as string);
            }
          } else if (typeof d.strip === 'string') {
            opensCity.add(d.strip);
          }
        }
      }
    }
    if (scene.id === 'city') {
      const defs = (scene.sprites as Record<string, unknown>[]) ?? [];
      for (const def of defs) {
        if (def.y !== 'ground') continue;
        if (typeof def.image === 'string') groundedCity.add(def.image);
        if (Array.isArray(def.images)) {
          for (const name of def.images) {
            if (typeof name === 'string') groundedCity.add(name);
          }
        }
      }
    }
    for (const name of sceneArt) {
      if (strips.has(name)) continue;
      sprites.add(name);
      if (scene.id === 'voyage') voyageSprites.add(name);
      if (scene.id === 'sea') seaSprites.add(name);
      if (scene.id === 'city') citySprites.add(name);
    }
  }
  for (const name of strips) sprites.delete(name);
  for (const name of strips) groundedSea.delete(name);
  for (const name of strips) citySprites.delete(name);
  return {
    strips,
    sprites,
    voyageSprites,
    seaSprites,
    groundedSea,
    additive,
    citySprites,
    groundedCity,
    spanCity,
    opensCity,
  };
}

/**
 * the grounded exception (sea): a reef part's bottom edge is
 * allowed to carry art, because the engine never exposes it.
 * drawReef (engine.ts) draws every cluster with its image bottom
 * exactly at the seabed — `const ground = SCENE_HEIGHT`,
 * `const top = ground - it.h` — and the satellites tuck at the
 * same base (`it.h - d.satH` inside the cluster's box, or
 * `ground - satH` on the fallback path), and the wreck's gap art
 * is drawn at `ground - h` too. the bottom row of a grounded
 * piece therefore coincides with the bottom row of the scene
 * itself, and the sea-front strip layer (330 tall, anchored
 * bottom, drawn after the reef layers) overlays the join. the
 * top, left and right edges of a grounded piece are exposed to
 * open water and are held to the full gate, top corners included;
 * only the bottom edge and the bottom corners are exempt.
 */
const GROUNDED_SEA_REASON =
  'bottom edge exempt: drawReef stands the piece on SCENE_HEIGHT, so the edge is the screen edge';

/* ------------------------------------------------------------------ */
/* the measurements                                                  */
/* ------------------------------------------------------------------ */

const BORDER = 4;
/** fraction of the outer-4px perimeter allowed to be opaque */
const BORDER_TOLERANCE = 0.005;
/**
 * the extreme corner block: an unkeyed box fills its frame corner
 * outright, while a diagonal subject (a shard rock corner to
 * corner in its own bounding box) only crosses the corner block's
 * inner reaches — so the box test samples the outermost 8x8, the
 * ground a real rectangle always holds
 */
const CORNER_BLOCK = 8;
const CORNER_TOLERANCE = 0.5;
/** additive sprites: mean border luminance must stay under this */
const ADDITIVE_BORDER_LUM = 10;
/**
 * additive sprites, per segment: the mean above can dilute one
 * bright border stub (a sliced glow edge running a short way
 * along one side) under its threshold, so every 32px segment of
 * the border band is gated on its own mean. the shipped wisps
 * measure 0 in every segment; the bound leaves a little
 * headroom for re-encodes.
 */
const ADDITIVE_SEGMENT_LUM = 4;
const ADDITIVE_SEGMENT = 32;

function borderOpaqueFraction(img: PngImage): number {
  const { width: w, height: h, data } = img;
  let opaque = 0;
  let total = 0;
  const alphaAt = (x: number, y: number) => data[(y * w + x) * 4 + 3];
  for (let x = 0; x < w; x++) {
    for (let y = 0; y < BORDER; y++) {
      total += 2;
      if (alphaAt(x, y) > 8) opaque++;
      if (alphaAt(x, h - 1 - y) > 8) opaque++;
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < BORDER; x++) {
      total += 2;
      if (alphaAt(x, y) > 8) opaque++;
      if (alphaAt(w - 1 - x, y) > 8) opaque++;
    }
  }
  return total ? opaque / total : 0;
}

function cornerMeanAlpha(img: PngImage, topOnly = false): number {
  const { width: w, height: h, data } = img;
  const S = Math.min(CORNER_BLOCK, w, h);
  let worst = 0;
  const corners: readonly (readonly [number, number])[] = topOnly
    ? [
        [0, 0],
        [w - S, 0],
      ]
    : [
        [0, 0],
        [w - S, 0],
        [0, h - S],
        [w - S, h - S],
      ];
  for (const [cx, cy] of corners) {
    let sum = 0;
    for (let y = cy; y < cy + S; y++) {
      for (let x = cx; x < cx + S; x++) sum += data[(y * w + x) * 4 + 3];
    }
    worst = Math.max(worst, sum / (S * S * 255));
  }
  return worst;
}

/** the opaque fraction of one edge's 4px band */
function edgeOpaqueFraction(img: PngImage, edge: 'top' | 'bottom' | 'left' | 'right'): number {
  const { width: w, height: h, data } = img;
  const alphaAt = (x: number, y: number) => data[(y * w + x) * 4 + 3];
  let opaque = 0;
  let total = 0;
  if (edge === 'top' || edge === 'bottom') {
    const y0 = edge === 'top' ? 0 : h - BORDER;
    for (let y = y0; y < y0 + BORDER; y++) {
      for (let x = 0; x < w; x++) {
        total++;
        if (alphaAt(x, y) > 8) opaque++;
      }
    }
  } else {
    const x0 = edge === 'left' ? 0 : w - BORDER;
    for (let x = x0; x < x0 + BORDER; x++) {
      for (let y = 0; y < h; y++) {
        total++;
        if (alphaAt(x, y) > 8) opaque++;
      }
    }
  }
  return total ? opaque / total : 0;
}

/**
 * the opaque fraction of one side edge's 4px band, measured only
 * over the rows above the bottom `groundFrac` of the frame — the
 * ground band of an open stretch (the park's hedge and fence line)
 * runs to the art's sides at the ground line, like every other
 * ground contact in this gate; what stands above the band (trees,
 * lamps) may not be sliced by the frame.
 */
function sideOpaqueFractionAbove(
  img: PngImage,
  edge: 'left' | 'right',
  groundFrac: number,
): number {
  const { width: w, height: h, data } = img;
  const alphaAt = (x: number, y: number) => data[(y * w + x) * 4 + 3];
  const x0 = edge === 'left' ? 0 : w - BORDER;
  const yEnd = Math.floor(h * (1 - groundFrac));
  let opaque = 0;
  let total = 0;
  for (let x = x0; x < x0 + BORDER; x++) {
    for (let y = 0; y < yEnd; y++) {
      total++;
      if (alphaAt(x, y) > 8) opaque++;
    }
  }
  return total ? opaque / total : 0;
}

function borderMeanLuminance(img: PngImage): number {
  const { width: w, height: h, data } = img;
  let sum = 0;
  let total = 0;
  const lumAt = (x: number, y: number) => {
    const i = (y * w + x) * 4;
    return (data[i] + data[i + 1] + data[i + 2]) / 3;
  };
  for (let x = 0; x < w; x++) {
    for (let y = 0; y < BORDER; y++) {
      total += 2;
      sum += lumAt(x, y) + lumAt(x, h - 1 - y);
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < BORDER; x++) {
      total += 2;
      sum += lumAt(x, y) + lumAt(w - 1 - x, y);
    }
  }
  return total ? sum / total : 0;
}

/** the worst mean luminance of any 32px segment of the border band */
function borderWorstSegmentLuminance(img: PngImage): number {
  const { width: w, height: h, data } = img;
  const lumAt = (x: number, y: number) => {
    const i = (y * w + x) * 4;
    return (data[i] + data[i + 1] + data[i + 2]) / 3;
  };
  let worst = 0;
  const run = (points: readonly (readonly [number, number])[]) => {
    let sum = 0;
    for (const [x, y] of points) sum += lumAt(x, y);
    if (points.length) worst = Math.max(worst, sum / points.length);
  };
  for (let x0 = 0; x0 < w; x0 += ADDITIVE_SEGMENT) {
    const top: [number, number][] = [];
    const bottom: [number, number][] = [];
    for (let x = x0; x < Math.min(x0 + ADDITIVE_SEGMENT, w); x++) {
      for (let y = 0; y < BORDER; y++) {
        top.push([x, y]);
        bottom.push([x, h - 1 - y]);
      }
    }
    run(top);
    run(bottom);
  }
  for (let y0 = 0; y0 < h; y0 += ADDITIVE_SEGMENT) {
    const left: [number, number][] = [];
    const right: [number, number][] = [];
    for (let y = y0; y < Math.min(y0 + ADDITIVE_SEGMENT, h); y++) {
      for (let x = 0; x < BORDER; x++) {
        left.push([x, y]);
        right.push([w - 1 - x, y]);
      }
    }
    run(left);
    run(right);
  }
  return worst;
}

const decoded = new Map<string, PngImage>();
function load(name: string): PngImage {
  let img = decoded.get(name);
  if (!img) {
    img = decodePng(readFileSync(resolve(ASSET_DIR, name)));
    decoded.set(name, img);
  }
  return img;
}

/* ------------------------------------------------------------------ */
/* the city's exemption classes. an edge is exempt only where the    */
/* builder provably covers it; everything else is gated outright.    */
/* the ratchet baseline that used to sit here (51 entries, worst     */
/* kb-base-27 at 0.63) is gone: the v5 city phase fixed the art      */
/* down to these classes.                                            */
/* ------------------------------------------------------------------ */

/**
 * kitbash bases (kb-base-*): drawKitbash stands the base on the
 * ground line and stacks the parts above it overlapping by
 * KIT_TUCK, so a base's bottom edge is the scene's ground line:
 * exempt. its top is NOT covered by right, whatever the stack:
 * mids draw at the stack's full width when present, but a stack
 * can carry no mid at all, and the roof always draws centered
 * and narrower than the front it crowns (kitRoofDrawWidth in
 * the stack precompute) — so in the common base+roof stack the
 * base's top corners stand exposed beside the roof against the
 * sky, and they are gated like any other corner: a base sliced
 * mid-facade at row 0 fills them and fails. two bases carry
 * designed art across their top rows and are excepted from the
 * corner check by name (CITY_BASE_TOP_EXCEPTIONS below): their
 * tops are the design, not a crop. its sides are the building's
 * corners, exposed to the street: gated.
 */
const CITY_BASE_REASON =
  'bottom edge exempt: the base stands on the ground line (drawKitbash); its top corners are gated — the roof draws centered and narrower, and a stack may carry no mid';
/**
 * the two bases whose top rows are designed art, excepted from
 * the base top-corner check by name: kb-base-16's flat cornice
 * slab runs across 23.2% of its top band and kb-base-23's
 * scalloped shop awning across 39.3% (every other base measures
 * ≤1.7% there); both verified in the v5 city frames. neither
 * fills its extreme corners today — the exception records that
 * their top rows are the design, so a repaint of either keeps
 * its cornice or awning without tripping the slice tripwire.
 */
const CITY_BASE_TOP_EXCEPTIONS: Record<string, string> = {
  'kb-base-16.png': 'designed flat cornice slab across its top rows',
  'kb-base-23.png': 'designed scalloped shop awning across its top rows',
};
/**
 * kitbash roofs (kb-roof-*): a roof is the stack's top part; its
 * bottom edge is its footing, drawn onto the part below inside
 * the same tuck overlap. its top, sides and top corners crown the
 * building against the sky: gated.
 */
const CITY_ROOF_REASON =
  'bottom edge exempt: the roof foots onto the part below inside the stack tuck (drawKitbash, KIT_TUCK)';
/**
 * ground sprites (a sprite def with y: 'ground'): the engine pins
 * the sprite's bottom to the ground line (less its groundOffset,
 * which lands the traffic sprites on the road surface the street
 * pass drew). the bottom row is the contact line — a ferris
 * wheel's foot, a tire's patch — never an exposed cut. the top,
 * sides and top corners stand against the sky or the street:
 * gated.
 */
const CITY_GROUNDED_REASON =
  'bottom edge exempt: the sprite stands on the ground line (y: ground), so the edge is its contact line';
/**
 * span art (a water gap's art, artAlt and backArt): the piece is
 * drawn at the open stretch's full width with its mass at the
 * waterline — a bottom-weighted silhouette profile. its sides
 * are exempt NOT because the neighbours cover them (the kitbash
 * cleanup can set a span's neighbour back up to ~a building
 * width, leaving the span's ends standing alone in the street);
 * they are exempt because there is almost nothing at the sides
 * to slice: measured on the shipped art, the side bands' upper
 * fifth is ≤0.09 opaque for the promenade and boardwalk pieces
 * and ≤0.07 for the bridge — what reaches the frame's sides is
 * the deck and the waterline running out of the picture at the
 * bottom. the one heavier side is the shore band (city-shore,
 * the bridge gap's backdrop), whose silhouette rises to 0.26 in
 * its right side's middle fifth; it is a backdrop profile drawn
 * behind the gap, and the rise is the design. its bottom is the
 * waterline at the ground. its top and top corners stand
 * against the sky: gated.
 */
const CITY_SPAN_REASON =
  'sides and bottom exempt: the span is a bottom-weighted silhouette — its side bands are near-empty above the waterline (upper fifth ≤0.09 opaque, bridge ≤0.07)';
/**
 * open art (a district strip that is not a span — the park): the
 * strip is drawn at its stretch's width with its bottom at the
 * ground line, so the bottom edge and the ground band at its
 * sides (the hedge and fence line, the bottom 15% of the frame)
 * are ground contact. above the band, a tree or lamp sliced by
 * the frame would read as a crop: gated, top corners included.
 */
const CITY_OPEN_REASON =
  'bottom and the side ground band exempt: the strip stands on the ground line (drawn at ground - h)';
const CITY_OPEN_GROUND_FRAC = 0.15;

describe('the asset gate', () => {
  const {
    voyageSprites,
    seaSprites,
    groundedSea,
    additive,
    citySprites,
    groundedCity,
    spanCity,
    opensCity,
  } = classify();

  it('the voyage sprites keep their art off their own frame edges', () => {
    const failures: string[] = [];
    for (const name of [...voyageSprites].sort()) {
      if (!name.endsWith('.png')) continue;
      if (additive.has(name)) continue;
      const img = load(name);
      const bf = borderOpaqueFraction(img);
      if (bf > BORDER_TOLERANCE) {
        failures.push(`${name}: ${(bf * 100).toFixed(1)}% of its border is opaque`);
      }
      const corner = cornerMeanAlpha(img);
      if (corner > CORNER_TOLERANCE) {
        failures.push(`${name}: a corner holds mean alpha ${corner.toFixed(2)} (an unkeyed box)`);
      }
    }
    expect(failures).toEqual([]);
  }, 300_000);

  it('the sea sprites keep their art off their exposed edges', () => {
    expect(seaSprites.size).toBeGreaterThan(0);
    expect(groundedSea.size).toBeGreaterThan(0);
    const failures: string[] = [];
    for (const name of [...seaSprites].sort()) {
      if (!name.endsWith('.png')) continue;
      const img = load(name);
      if (groundedSea.has(name)) {
        // GROUNDED_SEA_REASON: only the bottom edge is exempt.
        for (const edge of ['top', 'left', 'right'] as const) {
          const ef = edgeOpaqueFraction(img, edge);
          if (ef > BORDER_TOLERANCE) {
            failures.push(
              `${name}: ${(ef * 100).toFixed(1)}% of its exposed ${edge} edge is opaque (${GROUNDED_SEA_REASON})`,
            );
          }
        }
        const corner = cornerMeanAlpha(img, true);
        if (corner > CORNER_TOLERANCE) {
          failures.push(`${name}: a top corner holds mean alpha ${corner.toFixed(2)}`);
        }
      } else {
        const bf = borderOpaqueFraction(img);
        if (bf > BORDER_TOLERANCE) {
          failures.push(`${name}: ${(bf * 100).toFixed(1)}% of its border is opaque`);
        }
        const corner = cornerMeanAlpha(img);
        if (corner > CORNER_TOLERANCE) {
          failures.push(`${name}: a corner holds mean alpha ${corner.toFixed(2)} (an unkeyed box)`);
        }
      }
    }
    expect(failures).toEqual([]);
  }, 300_000);

  it('additive sprites fall to black at their borders', () => {
    expect(additive.size).toBeGreaterThan(0);
    const failures: string[] = [];
    for (const name of [...additive].sort()) {
      const img = load(name);
      const lum = borderMeanLuminance(img);
      if (lum > ADDITIVE_BORDER_LUM) {
        failures.push(`${name}: border luminance ${lum.toFixed(1)} does not fall to black`);
      }
      const seg = borderWorstSegmentLuminance(img);
      if (seg > ADDITIVE_SEGMENT_LUM) {
        failures.push(
          `${name}: a ${ADDITIVE_SEGMENT}px border segment holds luminance ${seg.toFixed(1)} — a bright border stub the border mean would dilute`,
        );
      }
    }
    expect(failures).toEqual([]);
  }, 300_000);

  it('the city sprites keep their art off their exposed edges', () => {
    expect(citySprites.size).toBeGreaterThan(0);
    expect(groundedCity.size).toBeGreaterThan(0);
    expect(spanCity.size).toBeGreaterThan(0);
    const failures: string[] = [];
    const checkEdges = (
      name: string,
      img: PngImage,
      edges: readonly ('top' | 'bottom' | 'left' | 'right')[],
      reason?: string,
    ) => {
      for (const edge of edges) {
        const ef = edgeOpaqueFraction(img, edge);
        if (ef > BORDER_TOLERANCE) {
          failures.push(
            `${name}: ${(ef * 100).toFixed(1)}% of its exposed ${edge} edge is opaque${reason ? ` (${reason})` : ''}`,
          );
        }
      }
    };
    const checkCorners = (name: string, img: PngImage, topOnly: boolean, reason?: string) => {
      const corner = cornerMeanAlpha(img, topOnly);
      if (corner > CORNER_TOLERANCE) {
        failures.push(
          `${name}: a ${topOnly ? 'top ' : ''}corner holds mean alpha ${corner.toFixed(2)} (an unkeyed box)${reason ? ` (${reason})` : ''}`,
        );
      }
    };
    for (const name of [...citySprites].sort()) {
      if (!name.endsWith('.png')) continue;
      if (additive.has(name)) continue;
      const img = load(name);
      if (name.startsWith('kb-base-')) {
        // CITY_BASE_REASON: the bottom is the ground line; the
        // sides and the top corners are exposed and gated. the
        // two named exceptions carry designed top art instead.
        checkEdges(name, img, ['left', 'right'], CITY_BASE_REASON);
        if (!CITY_BASE_TOP_EXCEPTIONS[name]) {
          checkCorners(name, img, true, CITY_BASE_REASON);
        }
      } else if (name.startsWith('kb-roof-')) {
        // CITY_ROOF_REASON: the bottom is the footing.
        checkEdges(name, img, ['top', 'left', 'right'], CITY_ROOF_REASON);
        checkCorners(name, img, true, CITY_ROOF_REASON);
      } else if (spanCity.has(name)) {
        // CITY_SPAN_REASON: the sides and bottom are the span's landings.
        checkEdges(name, img, ['top'], CITY_SPAN_REASON);
        checkCorners(name, img, true, CITY_SPAN_REASON);
      } else if (opensCity.has(name)) {
        // CITY_OPEN_REASON: the bottom and the side ground band
        // are ground contact; above the band the sides are gated.
        checkEdges(name, img, ['top'], CITY_OPEN_REASON);
        checkCorners(name, img, true, CITY_OPEN_REASON);
        for (const edge of ['left', 'right'] as const) {
          const ef = sideOpaqueFractionAbove(img, edge, CITY_OPEN_GROUND_FRAC);
          if (ef > BORDER_TOLERANCE) {
            failures.push(
              `${name}: ${(ef * 100).toFixed(1)}% of its ${edge} edge above the ground band is opaque (${CITY_OPEN_REASON})`,
            );
          }
        }
      } else if (groundedCity.has(name)) {
        // CITY_GROUNDED_REASON: only the bottom is exempt.
        checkEdges(name, img, ['top', 'left', 'right'], CITY_GROUNDED_REASON);
        checkCorners(name, img, true, CITY_GROUNDED_REASON);
      } else {
        const bf = borderOpaqueFraction(img);
        if (bf > BORDER_TOLERANCE) {
          failures.push(`${name}: ${(bf * 100).toFixed(1)}% of its border is opaque`);
        }
        checkCorners(name, img, false);
      }
    }
    expect(failures).toEqual([]);
  }, 300_000);
});
