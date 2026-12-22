import { appURL } from '@/platform/url-base';
/**
 * what a screensaver scene is. a scene is data, not code: layers that
 * scroll at their own speeds over one shared ground line, sprites that
 * drift or drive through, and the mood around them (sky, stars, moon,
 * rays, a pad of chords). the scenes ship as static files
 * (webui/static/screensaver/manifest.json + the art beside it) so the
 * same manifest can feed a renderer on the apps or the roku later; the
 * builtin copy below is the fallback when the fetch fails.
 */

import plan from '../../../../../static/screensaver/journey.json';
import { paintings } from './festive';

export interface SceneSky {
  from: string;
  to: string;
}

export interface SceneMoon {
  /** center, as a fraction of the scene width / height */
  x: number;
  y: number;
  /** radius in scene units (the scene is 1080 tall) */
  r: number;
}

export interface StarLayer {
  count: number;
  /** scroll speed in scene units per second */
  speed: number;
  size: number;
  twinkle?: boolean;
}

/** soft pools of light a layer casts, e.g. under its street lamps */
export interface LayerGlow {
  /** lamp positions as fractions of the tile width */
  points: number[];
  /** pool center height as a fraction of the layer height */
  y: number;
  /** pool radius in scene units; drawn squashed, like light on a street */
  radius: number;
  color: string;
  /** 0..1 peak strength */
  alpha: number;
}

/** a band of haze drawn between two layers, for depth */
export interface SceneFog {
  /** drawn right after this layer index */
  after: number;
  color: string;
  /** peak alpha at the band's middle */
  alpha: number;
  /** band top and bottom as fractions of the scene height */
  from: number;
  to: number;
}

/**
 * a kitbash layer: instead of one panoramic strip tiled (and, in the
 * old engine, mirror-tiled) across the screen, the renderer assembles
 * buildings on the fly from part pools — a base, a stack of mid
 * sections, a roof — rolled from a seeded rng as they enter. hundreds
 * of combinations from a few dozen parts, and no building ever appears
 * mirrored: mirroring background architecture is banned outright.
 */
export interface KitbashDef {
  /** ground-floor facades; a building starts with one */
  bases: string[];
  /** window-grid sections, stacked to reach the band's height */
  mids: string[];
  /** roof pieces; a building ends with one */
  roofs: string[];
  /** building front widths, in scene units */
  minWidth: number;
  maxWidth: number;
  /**
   * a ceiling on a building's total drawn height, in scene units:
   * the stacker stops adding sections rather than grow a tower that
   * swallows the sky (and the moon) whole
   */
  maxHeight?: number;
  /**
   * how much skyline the builder lays out before the cycle repeats,
   * in scene units: shorter cycles bring every district back around
   * sooner. defaults to the engine's shared floor when absent
   */
  cycleMin?: number;
  /**
   * the least number of gap stretches the built cycle must hold:
   * the layout keeps laying district passes past cycleMin until a
   * gap place (the waterfront, the river) has recurred this many
   * times, so a place is somewhere the viewer keeps arriving at
   * rather than a once-a-cycle rumour. only counts when some
   * district carries a gap
   */
  minGapSegments?: number;
  /**
   * the parts of town this skyline travels through: consecutive
   * stretches rolled from themed sub-pools, so a scroll reads as a
   * journey — downtown towers ease down into a brownstone row, the
   * theater signs cluster together, the waterfront opens onto the
   * bridge — instead of one uniform mix repeating. when a layer
   * carries districts, the builder lays them out in a shuffled
   * sequence (every district once per pass) until the cycle is full.
   */
  districts?: KitbashDistrict[];
  /** lit signage painted onto specific parts at draw time */
  signs?: KitbashSign[];
  /**
   * per-part drawn-width caps, as a fraction of the building's
   * width: equipment roofs (an AC cluster, a machine housing) and
   * blade signs are rooftop furniture, not second buildings — left
   * at full width they sit on the facade like a boombox on a shelf
   */
  roofWidths?: KitbashRoofWidth[];
  /**
   * roofs the builder keeps rare: a roll that lands on one usually
   * re-rolls away, and never keeps it on a narrow building, so a
   * signature sign stays a sighting instead of a rhythm
   */
  rareRoofs?: string[];
  /**
   * signature parts: pieces so distinctive that a second sighting
   * close by reads as a copy-paste tell (a neon arrow, a glass
   * pyramid). the builder keeps a signature part's appearances a
   * long scroll apart inside one skyline cycle, and the city splits
   * its signature roofs between the depth planes, so the same piece
   * never shows twice inside one screenful across all planes either.
   */
  signature?: KitbashSignature;
}

/** the distinctive parts of a kitbash pool, by pool kind */
export interface KitbashSignature {
  bases?: string[];
  mids?: string[];
  roofs?: string[];
}

/**
 * one part of town inside a kitbash skyline: a consecutive stretch
 * of the scroll rolled from its own themed sub-pools (which must be
 * subsets of the layer's pools). heights ease toward the district's
 * scale building by building, so districts step into each other like
 * a real street changing character instead of teleporting.
 */
export interface KitbashDistrict {
  /** the stretch's name, for tests and debugging */
  name: string;
  /** the stretch's length along the scroll, in scene units */
  minLength: number;
  maxLength: number;
  /** themed sub-pools; a kind left out falls back to the layer pool */
  bases?: string[];
  mids?: string[];
  roofs?: string[];
  /**
   * building target heights scale by this much in this part of
   * town: downtown pushes past 1, the brownstones and the
   * waterfront step down toward half
   */
  heightScale?: number;
  /**
   * the whole stretch is this ground strip instead of buildings:
   * a park, drawn flat at the ground line while the planes behind
   * it carry on — the foreground opens up for a while
   */
  strip?: string;
  /**
   * an open stretch inside the district where no buildings roll:
   * the river gap at the waterfront, with the bridge across it
   */
  gap?: KitbashGap;
}

/** an open stretch inside a district: no buildings, just the place */
export interface KitbashGap {
  /** the stretch's length along the scroll, in scene units */
  minLength: number;
  maxLength: number;
  /** art drawn flat at the ground across the stretch (a bridge, a promenade) */
  art?: string;
  /**
   * a second take on the ground art: consecutive gaps in a cycle
   * alternate between the two, so the same stretch of waterfront
   * never repeats itself inside one skyline
   */
  artAlt?: string;
  /**
   * backdrop art drawn behind the ground art, bottom-anchored at
   * the ground line: the far shore's skyline across the bay, behind
   * the bridge
   */
  backArt?: string;
  /** open water fills the ground under the art (the bay) */
  water?: boolean;
  /**
   * the water draws in front, over the street: the near waterfront,
   * where the river itself is the foreground and the promenade
   * stands at its edge — not a bay glimpsed behind the buildings
   */
  front?: boolean;
}

/** a drawn-width cap for one roof part, as a fraction of its building */
export interface KitbashRoofWidth {
  file: string;
  /** 0..1 of the building's front width */
  frac: number;
}

/**
 * a reef layer: the seabed answer to the kitbash skyline. instead of
 * one panoramic strip mirror-tiled across the screen (the old sea's
 * visible seam, its cloned coral), the renderer assembles the reef
 * on the fly from independent part silhouettes — coral clusters,
 * rocks, anemone tufts, kelp — rolled from a seeded rng as they
 * enter, each part sitting on the seabed at its natural aspect. no
 * part is ever mirrored and no two neighbours repeat, so the reef
 * reads as a place, not a wallpaper loop.
 */
export interface ReefDef {
  /** the seabed parts: coral clusters, rocks, sponges, kelp */
  parts: string[];
  /**
   * small ground scatter (starfish patches, shell beds, urchins):
   * a cluster sometimes gains one at its feet, drawn behind the
   * main part, so the seabed floor is dressed, not bare
   */
  scatter?: string[];
  /** cluster widths, in scene units */
  minWidth: number;
  maxWidth: number;
  /** stretches of seabed with their own character (see ReefZone) */
  zones?: ReefZone[];
  /**
   * signature parts: pieces distinctive enough that a second
   * sighting close by reads as a copy-paste tell (a barrel sponge,
   * a treasure chest). the builder keeps their appearances a long
   * scroll apart inside one reef cycle.
   */
  signature?: string[];
  /**
   * parts that sway in the current (kelp): drawn in horizontal
   * slices whose offset grows toward the tip, like the jellyfish's
   * tentacles, so the forest moves instead of standing painted
   */
  sway?: string[];
  /**
   * parts exempt from the cluster height cap: kelp is MEANT to
   * tower past its band toward the light. everything else gets its
   * width trimmed until the cluster fits ~1.35x the band height,
   * so a wide fan cannot grow into a tower by aspect alone
   */
  tall?: string[];
  /**
   * how much seabed the builder lays out before the cycle repeats,
   * in scene units: shorter cycles bring every zone back around
   * sooner. defaults to the engine's shared floor when absent
   */
  cycleMin?: number;
}

/**
 * one stretch of seabed inside a reef cycle: a zone is to the reef
 * what a district is to the skyline — a consecutive run rolled from
 * its own themed sub-pool while the light and scale ease toward the
 * zone's character, so a scroll travels: bright shallows, the reef
 * proper, a kelp forest, the wreck, and at the cycle's dark edge
 * the abyss, sparse and huge, with bioluminescent specks.
 */
export interface ReefZone {
  /** the stretch's name, for tests and debugging */
  name: string;
  /** the stretch's length along the scroll, in scene units */
  minLength: number;
  maxLength: number;
  /** themed sub-pool; left out, the zone rolls the layer's pool */
  parts?: string[];
  /** cluster size scale in this stretch (the abyss grows them) */
  scale?: number;
  /**
   * the light over this stretch, -1 (abyss dark) to 1 (shallows
   * bright): clusters wash toward sunlit cyan or sink toward deep
   * blue by it, easing in over the first clusters of the stretch
   */
  light?: number;
  /** 0..1: how tightly clusters pack; the abyss leaves gaps */
  density?: number;
  /**
   * the whole stretch is this ground strip instead of clusters:
   * a sand flat, drawn flat at the seabed while the planes behind
   * carry on
   */
  strip?: string;
  /**
   * an open stretch inside the zone where no clusters roll: the
   * shipwreck's place on the seabed, its hull drawn as gap art
   */
  gap?: KitbashGap;
}

/**
 * a field layer: the space answer to the kitbash skyline and the
 * reef. instead of one panoramic nebula strip mirror-tiled across
 * the screen (the old voyage's static wallpaper), the renderer
 * assembles the plane on the fly from independent floating parts —
 * nebula clouds, moons, galaxies, tumbling asteroids — rolled from
 * a seeded rng as they enter, each drifting at its own height in
 * the band. no part is ever mirrored and no two neighbours repeat,
 * so the plane reads as a journey, not a loop.
 */
export interface FieldDef {
  /** the floating parts: clouds, moons, galaxies, rocks, debris */
  parts: string[];
  /** part widths, in scene units */
  minWidth: number;
  maxWidth: number;
  /**
   * the band the parts float in: their centers land between these
   * fractions of the scene height. left out, the whole frame.
   */
  bandTop?: number;
  bandBottom?: number;
  /** stretches of the journey with their own character (see FieldRegion) */
  regions?: FieldRegion[];
  /**
   * signature parts: pieces distinctive enough that a second
   * sighting close by reads as a copy-paste tell (a spiral galaxy).
   * the builder keeps their appearances a long scroll apart inside
   * one field cycle.
   */
  signature?: string[];
  /**
   * parts that tumble as they drift (asteroids, wreckage): drawn
   * rotated by a slow seeded spin rolled per item, so no two rocks
   * turn in step. art that must keep its bearing (a nebula cloud)
   * stays out of the list.
   */
  spin?: string[];
  /**
   * parts rendered additively (globalCompositeOperation 'screen'):
   * glows and gas wisps whose art lives on pure black with the
   * light falling to black at every edge. they carry no alpha
   * matte, so they bypass the scratch grading entirely — a wash
   * over a black-backed sprite would paint its rectangle.
   */
  additive?: string[];
  /**
   * how much sky the builder lays out before the cycle repeats, in
   * scene units: shorter cycles bring every region back around
   * sooner. defaults to the engine's shared floor when absent
   */
  cycleMin?: number;
}

/**
 * one stretch of the journey inside a field cycle: a region is to
 * the field what a district is to the skyline and a zone is to the
 * reef — a consecutive run rolled from its own themed sub-pool
 * while the light and the region's character color ease in, so a
 * scroll travels: a nebula field, the ringed giant's long dwell,
 * the asteroid belt, the station's approach, and at the cycle's
 * dark edge the deep field and its black hole. a region may hold
 * a hero instead of traffic: a gap inside it where no parts roll,
 * just the place itself, drawn large at its own height.
 */
export interface FieldRegion {
  /** the stretch's name, for tests and debugging */
  name: string;
  /** the stretch's length along the scroll, in scene units */
  minLength: number;
  maxLength: number;
  /** themed sub-pool; left out, the region rolls the layer's pool */
  parts?: string[];
  /** part size scale in this stretch */
  scale?: number;
  /** 0..1: how tightly parts pack; the deep field leaves voids */
  density?: number;
  /**
   * the light over this stretch, -1 (deep field dark) to 1
   * (nebula bright): parts wash toward pale starlight or sink
   * toward black by it, easing in over the first parts of the
   * stretch
   */
  light?: number;
  /**
   * the region's character color: parts wash toward it as the
   * region eases in, and a soft tint of it lies over the region's
   * whole span of backdrop, so the nebula itself changes mood as
   * the journey crosses from one region to the next
   */
  tint?: string;
  /**
   * an open stretch inside the region where no parts roll: the
   * hero's place in the sky — the ringed giant, the station, the
   * black hole — drawn at the gap's own height
   */
  gap?: FieldGap;
}

/** a field region's hero gap: a kitbash gap that floats */
export interface FieldGap extends KitbashGap {
  /** the hero's center, as a fraction of the scene height */
  y?: number;
  /**
   * small lights on the hero art that blink (a station's beacons):
   * positions as fractions of the hero's drawn rect
   */
  beacons?: FieldBeacon[];
}

/** one blinking light on a hero, as fractions of its drawn rect */
export interface FieldBeacon {
  x: number;
  y: number;
  /** light color; warm white if omitted */
  color?: string;
}

/**
 * words on a part's blank sign face, drawn by the renderer as glowing
 * letters: a marquee that ships empty reads as a placeholder box, so
 * the sign-bearing parts carry their text in the manifest instead of
 * baking it into the art (one pool serves every skyline band).
 */
export interface KitbashSign {
  /** the part art this sign belongs to (a base or roof file) */
  file: string;
  /** the words on the sign; a marquee, not a novel */
  text: string;
  /** letter color (the glow takes the same hue); warm amber if omitted */
  color?: string;
  /** vertical center of the sign face, as a fraction of the part's height */
  y?: number;
  /** letter height, as a fraction of the part's height */
  size?: number;
}

/**
 * a piece of street furniture standing on the sidewalk: a newsstand,
 * a hot dog cart, a steam vent. the street draws them anchored to
 * its own scroll, one every `every` units, so they stay grounded on
 * the sidewalk and never bunch up or overlap.
 */
export interface StreetProp {
  file: string;
  /** drawn width in scene units; the height follows the art */
  width: number;
  /** one of these stands every so many scene units of street */
  every: number;
}

/** the street at the bottom of the city: drawn, not tiled art */
export interface SceneStreet {
  /** band height in scene units */
  height: number;
  /** scroll speed in scene units per second (the near lane's pace) */
  speed: number;
  /** a lamp pool every so many scene units along the sidewalk */
  lampEvery?: number;
  /** street furniture on the sidewalk (the city) */
  props?: StreetProp[];
}

export interface SceneLayer {
  /** the strip's art; empty when the layer is a kitbash assembly */
  image: string;
  /** scroll speed in scene units per second; 0 is still */
  speed: number;
  /** drawn height in scene units; the width follows the art's aspect */
  height: number;
  opacity?: number;
  /** atmospheric depth: the art is mixed toward this color */
  tint?: string;
  tintAmount?: number;
  /**
   * depth plane, 0 (far) to 1 (near): with a scene haze color set,
   * the renderer grades the layer toward the haze by (1 - depth) and
   * bakes its silhouette solid, so far planes melt into the sky and
   * stars can never bleed through a rooftop. an explicit tint wins
   * over the grade's color, and a tinted strip's backing bakes toward
   * the sky it sits against rather than the haze, so it still reads
   * right at dawn and dusk.
   */
  depth?: number;
  /** assemble this layer from parts instead of tiling one strip */
  kitbash?: KitbashDef;
  /** assemble this layer as a reef from seabed parts (the sea) */
  reef?: ReefDef;
  /** assemble this layer as a field of floating parts (the voyage) */
  field?: FieldDef;
  /** 'bottom' layers share the one ground baseline; 'top' hangs from 0 */
  anchor?: 'bottom' | 'top';
  /**
   * alternate art cycled tile by tile instead of mirror-tiling, so a
   * strip with an obvious mirror seam gets variety instead: the cycle
   * is [image, ...variants], each at the same drawn height
   */
  variants?: string[];
  /** pools of light at fixed points along the strip */
  glow?: LayerGlow;
  /** the strip carries tiny lights that twinkle (a distant city band) */
  twinkle?: boolean;
}

export interface SceneSprite {
  image: string;
  /** drawn width in scene units; the height follows the art's aspect */
  width: number;
  /** center height as a fraction of the scene, or 'ground' to sit on the baseline */
  y: number | 'ground';
  /** scene units up from the very bottom when y is 'ground' */
  groundOffset?: number;
  /** scene units per second; the sign is the direction */
  speed: number;
  count: number;
  /** gentle vertical bob, in scene units */
  bob?: number;
  bobSpeed?: number;
  opacity?: number;
  /** mirror the art when it travels left */
  flip?: boolean;
  /** starting center, as a fraction of the scene width (count 1) */
  x?: number;
  /**
   * per-instance variety, 0..1: instances spread across a 0.7–1.15
   * scale range, the smaller ones drawn fainter, seeded by instance
   * index so the layout is the same every open
   */
  variance?: number;
  /** the art is a ringed planet: the engine splits disc and ring apart */
  ring?: boolean;
  /** atmospheric depth for creatures: the art is mixed toward this color */
  tint?: string;
  tintAmount?: number;
  /**
   * clear space kept between this sprite's own instances, in scene
   * units: a faster instance rides up behind a slower one instead of
   * overlapping it (traffic lanes)
   */
  minGap?: number;
  /** draw right after this layer index instead of over every layer */
  layer?: number;
  /**
   * a rare visitor: hidden until a spawn timer fires, it crosses once
   * and hides again. the wait between visits is a seeded roll between
   * these two, in seconds; the first visit comes much sooner
   */
  spawnEveryMin?: number;
  spawnEveryMax?: number;
  /** alternate art cycled per instance: instance i draws [image, ...images][i % n] */
  images?: string[];
  /** a second sprite drawn under this one, anchored at its underside (a jellyfish's tentacles) */
  underside?: string;
  /** per-instance undersides, parallel to [image, ...images] */
  undersides?: string[];
  /** how much of the underside's height tucks under the main art, 0..1 */
  undersideOverlap?: number;
  /** per-instance tint palette, cycled like images; replaces the single tint */
  tints?: string[];
  /** per-instance vertical scatter, as a fraction of the scene height */
  yJitter?: number;
  /** swim-bend strength: the tail's max sway in scene units when it undulates */
  swim?: number;
  /** a jellyfish: the bell pulses and its tentacles follow the same phase */
  pulse?: boolean;
  /** paddle wobble: max roll in radians, synced to the distance travelled */
  wobble?: number;
  /** glide flap: scaleY oscillation strength, 0..1 */
  flap?: number;
  /** a slow tumble, in radians per second */
  spin?: number;
  /** fade in and out across the crossing instead of popping at the edges */
  fade?: boolean;
  /** a small light blinking at the sprite's top corner */
  blink?: boolean;
  /** a timed visitor pauses mid-crossing for this many seconds to hover */
  hover?: number;
  /** vertical flutter amplitude in scene units, tied to its travel (bats) */
  flutter?: number;
  /**
   * per-instance jitter, 0..1: on top of any variance, each instance
   * rolls a seeded brightness/temperature bake, a small scale spread
   * and a faint opacity spread, so two instances of one sprite never
   * read as clones
   */
  jitter?: number;
  /**
   * depth plane, 0 (far) to 1 (near): with a scene haze color set and
   * no tint of its own, the sprite is graded toward the haze by
   * (1 - depth), the same rule the layers follow
   */
  depth?: number;
  /**
   * this sprite is not one fish but a bait school: this many small
   * fish drawn as one shimmering ribbon that undulates as it
   * travels, each fish offset along a traveling sine instead of
   * cloned into a grid. the def's width is one fish's width.
   */
  schoolOf?: number;
  /** a resident's behaviour around its home instead of plain travel */
  behavior?: 'dart' | 'school';
  /** how far a darting resident bursts from home, in scene units */
  dartRange?: number;
  /** only visits while this holiday is active */
  holiday?: string;
}

export interface SceneAudio {
  wave: OscillatorType;
  /** 0..1, scaled by the synth's own quiet ceiling */
  volume: number;
  /** pad chords as frequencies, cycled slowly */
  chords: number[][];
}

export interface SceneDef {
  id: string;
  name: string;
  /** the color behind everything */
  background: string;
  sky?: SceneSky;
  /** sky palettes for the day's edges; the engine blends by local hour */
  skyDawn?: SceneSky;
  skyDusk?: SceneSky;
  moon?: SceneMoon;
  stars?: StarLayer[];
  /** soft light shafts from the top (under the sea) */
  rays?: boolean;
  /** bands of haze between layers */
  fog?: SceneFog[];
  /** rising bubble streams off the reef (under the sea) */
  bubbles?: boolean;
  /** a faint light shimmer drifting along the bottom (under the sea) */
  caustics?: boolean;
  /** an occasional shooting star crosses the sky */
  shootingStars?: boolean;
  /** a bright undulating shimmer where the water meets the light */
  shimmer?: boolean;
  /** drifting particulate at two depths (plankton, space dust) */
  motes?: boolean;
  /** the star field gathers into a milky-way band */
  starBand?: boolean;
  /**
   * the scene's atmospheric haze color: depth-graded layers and
   * sprites melt toward it the farther their plane sits
   */
  haze?: string;
  /** how hard the far plane melts into the haze, 0..1 */
  hazeAmount?: number;
  /** a drawn street along the bottom (the city) */
  street?: SceneStreet;
  /** searchlight beams sweeping the sky from the skyline */
  searchlights?: boolean;
  layers: SceneLayer[];
  sprites: SceneSprite[];
  audio?: SceneAudio;
  clock?: boolean;
}

export interface ScreensaverManifest {
  version: number;
  scenes: SceneDef[];
}

export const SCENE_HEIGHT = 1080;

export const assetURL = (file: string) => appURL(`/static/screensaver/${file}`);

/** a kitbash part pool: kb-<kind>-01 .. kb-<kind>-NN */
const kbPool = (kind: string, n: number): string[] =>
  Array.from({ length: n }, (_, i) => `kb-${kind}-${String(i + 1).padStart(2, '0')}.png`);

/** kb-base-05 was a two-face corner cafe — the one base drawn in
 *  3/4 view — and is retired; the frontal cafe is kb-base-27 */
const KB_BASES = [
  ...kbPool('base', 23).filter((f) => f !== 'kb-base-05.png'),
  'kb-base-25.png',
  'kb-base-26.png',
  'kb-base-27.png',
];
const KB_MIDS = kbPool('mid', 28);
/** the pink blade-sign mid is the mid plane's signature; the other
 *  planes roll without it, so it can never double up across planes */
const KB_MIDS_NO_BLADE = KB_MIDS.filter((f) => f !== 'kb-mid-09.png');

/**
 * roofs split by depth plane. the common pool (water towers, vents,
 * chimney pots, plain parapets) rolls everywhere; each plane then
 * owns a set of signature roofs the other planes never roll, so a
 * distinctive piece — the neon arrow, the glass gable, the CINEMA
 * billboard — appears on one plane only, and the signature spacing
 * rule keeps even that plane from repeating it inside a screenful.
 * the near plane owns the big set-dressing roofs (the garden, the
 * deco crown, the landing platform): at near scale their detail
 * reads, while on a far plane they would just be noise.
 */
const KB_ROOFS_COMMON = [
  'kb-roof-02.png',
  'kb-roof-09.png',
  'kb-roof-19.png',
  'kb-roof-20.png',
  'kb-roof-22.png',
  'kb-roof-23.png',
  'kb-roof-24.png',
  'kb-roof-27.png',
];
const KB_SIG_ROOFS_FAR = ['kb-roof-01.png', 'kb-roof-05.png', 'kb-roof-17.png'];
/** kb-roof-03 was a leaning glass panel still drawn in 3/4 view —
 *  the one roof the flat-frontal regeneration missed — and is
 *  retired from the pools rather than pasted onto frontal fronts */
const KB_SIG_ROOFS_MID = ['kb-roof-04.png', 'kb-roof-08.png', 'kb-roof-14.png'];
const KB_SIG_ROOFS_NEAR = [
  'kb-roof-06.png',
  'kb-roof-07.png',
  'kb-roof-10.png',
  'kb-roof-11.png',
  'kb-roof-12.png',
  'kb-roof-13.png',
  // kb-roof-15 (the angled light-block slab) was a common roof
  // until v5: it rolled on every plane, so one frame could crown
  // two buildings on two planes with the same slab. as a near
  // signature the spacing rule keeps it to one per screenful.
  'kb-roof-15.png',
  'kb-roof-16.png',
  'kb-roof-18.png',
  'kb-roof-21.png',
  'kb-roof-25.png',
  'kb-roof-26.png',
  // the gargoyle: a flat frontal stone statue on its ledge,
  // generated for v4 and refused, landed in the v5 pass
  'kb-roof-28.png',
];
const KB_ROOFS_FAR = [...KB_ROOFS_COMMON, ...KB_SIG_ROOFS_FAR];
const KB_ROOFS_MID = [...KB_ROOFS_COMMON, ...KB_SIG_ROOFS_MID];
const KB_ROOFS_NEAR = [...KB_ROOFS_COMMON, ...KB_SIG_ROOFS_NEAR];
/** sign-bearing bases are signatures on every plane: a second
 *  theater or record store in the same screenful reads as a clone.
 *  the subway entrance (kb-base-11) keeps the same spacing: its
 *  mansard-capped stack is the most recognisable front in the pool,
 *  and two of them inside one screenful was the bridge frame's
 *  loudest repeat */
const KB_SIG_BASES = [
  'kb-base-04.png',
  'kb-base-11.png',
  'kb-base-14.png',
  'kb-base-16.png',
  // the DINER storefront (its sign is in KB_SIGNS): it repeated
  // inside a single frame in the v4-06 capture, storefronts with
  // names on them are signatures whether or not they carry a
  // painted sign entry
  'kb-base-20.png',
];

/**
 * roofs that must not span their building: the AC fan pair and the
 * machine housing are equipment, the dish platform a low rig, and
 * the neon arrow a sign — signs hug their building, they do not
 * tower over it. capped as a fraction of the front's width, on
 * every plane that rolls them.
 */
const KB_ROOF_WIDTHS: KitbashRoofWidth[] = [
  { file: 'kb-roof-22.png', frac: 0.55 },
  { file: 'kb-roof-12.png', frac: 0.55 },
  { file: 'kb-roof-20.png', frac: 0.6 },
  { file: 'kb-roof-16.png', frac: 0.55 },
];

/** the neon arrow is a rare sighting, not a resident */
const KB_RARE_ROOFS = ['kb-roof-16.png'];

/**
 * the sign faces in the pool, with the words they carry: positions
 * measured off the art (the theater's marquee band, the deco oval,
 * the billboard's panel, the wide purple sign), so the letters land
 * on the blank face and nowhere else.
 */
const KB_SIGNS: KitbashSign[] = [
  {
    file: 'kb-base-04.png',
    text: 'SOULSYNC',
    color: '#8a2b23',
    y: 0.54,
    size: 0.075,
  },
  {
    file: 'kb-base-14.png',
    text: 'JAZZ',
    color: '#ffd166',
    y: 0.29,
    size: 0.065,
  },
  {
    file: 'kb-base-16.png',
    text: 'VINYL',
    color: '#ffd166',
    y: 0.36,
    size: 0.038,
  },
  {
    file: 'kb-base-17.png',
    text: 'ON AIR',
    color: '#ff5d5d',
    y: 0.55,
    size: 0.045,
  },
  {
    file: 'kb-base-20.png',
    text: 'DINER',
    color: '#7bf1a8',
    y: 0.44,
    size: 0.04,
  },
  {
    file: 'kb-base-25.png',
    text: 'BOOKS',
    color: '#ffd166',
    y: 0.47,
    size: 0.04,
  },
  {
    file: 'kb-roof-04.png',
    text: 'CINEMA',
    color: '#ff8ad8',
    y: 0.32,
    size: 0.16,
  },
  {
    file: 'kb-roof-21.png',
    text: 'HOTEL',
    color: '#ffb37a',
    y: 0.4,
    size: 0.24,
  },
  // the subway entrance's header panel is narrow and shares its
  // band with the art's own down arrow, so the sign is the short
  // station name, not a full service banner
  {
    file: 'kb-base-11.png',
    text: '42 ST',
    color: '#f2ead8',
    y: 0.28,
    size: 0.055,
  },
  // the theater blade marquee (kb-mid-18) shipped with a blank
  // bulb-framed panel; the word sits in the panel's centre
  {
    file: 'kb-mid-18.png',
    text: 'LIVE',
    color: '#ffd9a0',
    y: 0.49,
    size: 0.075,
  },
];

/**
 * the parts of town, as themed sub-pools of the layer pools above.
 * every district list is intersected with the plane's own pool when
 * the scene loads, so a district never rolls a part its plane does
 * not carry (the far plane's theater roofs are a thinner set than
 * the near plane's, and that is fine — distance simplifies).
 */
const DT_BASES = [
  'kb-base-03.png',
  'kb-base-07.png',
  'kb-base-09.png',
  'kb-base-10.png',
  'kb-base-13.png',
  'kb-base-16.png',
  'kb-base-19.png',
  'kb-base-25.png',
];
const DT_MIDS = [
  'kb-mid-02.png',
  'kb-mid-03.png',
  'kb-mid-07.png',
  'kb-mid-08.png',
  'kb-mid-11.png',
  'kb-mid-13.png',
  'kb-mid-14.png',
  'kb-mid-15.png',
  'kb-mid-22.png',
  'kb-mid-25.png',
  'kb-mid-27.png',
];
const DT_ROOFS = [
  'kb-roof-01.png',
  'kb-roof-04.png',
  'kb-roof-05.png',
  'kb-roof-08.png',
  'kb-roof-09.png',
  'kb-roof-11.png',
  'kb-roof-13.png',
  'kb-roof-17.png',
  'kb-roof-22.png',
  'kb-roof-24.png',
];
const TH_BASES = [
  'kb-base-04.png',
  'kb-base-06.png',
  'kb-base-12.png',
  'kb-base-14.png',
  'kb-base-17.png',
  'kb-base-18.png',
  'kb-base-20.png',
  'kb-base-26.png',
  'kb-base-27.png',
];
const TH_MIDS = [
  'kb-mid-01.png',
  'kb-mid-05.png',
  'kb-mid-09.png',
  'kb-mid-12.png',
  'kb-mid-16.png',
  'kb-mid-18.png',
  'kb-mid-24.png',
  'kb-mid-26.png',
];
const TH_ROOFS = [
  'kb-roof-01.png',
  'kb-roof-02.png',
  'kb-roof-04.png',
  'kb-roof-06.png',
  'kb-roof-08.png',
  'kb-roof-09.png',
  'kb-roof-14.png',
  'kb-roof-15.png',
  'kb-roof-16.png',
  'kb-roof-20.png',
  'kb-roof-21.png',
  'kb-roof-27.png',
  'kb-roof-28.png',
];
const BR_BASES = [
  'kb-base-01.png',
  'kb-base-02.png',
  'kb-base-08.png',
  'kb-base-15.png',
  'kb-base-21.png',
  'kb-base-22.png',
  'kb-base-23.png',
];
const BR_MIDS = [
  'kb-mid-01.png',
  'kb-mid-04.png',
  'kb-mid-06.png',
  'kb-mid-17.png',
  'kb-mid-19.png',
  'kb-mid-20.png',
  'kb-mid-23.png',
  'kb-mid-28.png',
];
const BR_ROOFS = [
  'kb-roof-02.png',
  'kb-roof-07.png',
  'kb-roof-10.png',
  'kb-roof-15.png',
  'kb-roof-18.png',
  'kb-roof-19.png',
  'kb-roof-20.png',
  'kb-roof-23.png',
  'kb-roof-25.png',
  'kb-roof-26.png',
  'kb-roof-27.png',
];
const WF_BASES = [
  'kb-base-02.png',
  'kb-base-08.png',
  'kb-base-11.png',
  'kb-base-15.png',
  'kb-base-23.png',
];
const WF_MIDS = [
  'kb-mid-01.png',
  'kb-mid-04.png',
  'kb-mid-06.png',
  'kb-mid-17.png',
  'kb-mid-19.png',
  'kb-mid-20.png',
  'kb-mid-28.png',
];
const WF_ROOFS = [
  'kb-roof-02.png',
  'kb-roof-15.png',
  'kb-roof-18.png',
  'kb-roof-19.png',
  'kb-roof-26.png',
  'kb-roof-27.png',
];

/** the far skyline's districts: silhouettes at distance, and the
 *  waterfront opening onto the bay — the bridge lives here, a
 *  guaranteed part of the town rather than a passing sprite */
const CITY_DISTRICTS_FAR: KitbashDistrict[] = [
  {
    name: 'downtown',
    minLength: 1000,
    maxLength: 1600,
    bases: DT_BASES,
    mids: DT_MIDS,
    roofs: DT_ROOFS,
    heightScale: 1.15,
  },
  {
    name: 'theater',
    minLength: 800,
    maxLength: 1250,
    bases: TH_BASES,
    mids: TH_MIDS,
    roofs: TH_ROOFS,
    heightScale: 1,
  },
  {
    name: 'brownstone',
    minLength: 900,
    maxLength: 1450,
    bases: BR_BASES,
    mids: BR_MIDS,
    roofs: BR_ROOFS,
    heightScale: 0.7,
  },
  {
    name: 'waterfront',
    // the waterfront carries a bigger share of the far cycle than
    // any other district (see CITY_DISTRICTS_NEAR): the far plane
    // crawls, so a place's share of the cycle is the only say in
    // how often a viewer ever reaches it — the bridge is up a
    // third of the time now, not a fifth
    minLength: 2500,
    maxLength: 3400,
    bases: WF_BASES,
    mids: WF_MIDS,
    roofs: WF_ROOFS,
    heightScale: 0.55,
    gap: {
      minLength: 1900,
      maxLength: 2400,
      art: 'city-bridge.png',
      backArt: 'city-shore.png',
      water: true,
    },
  },
];

/** the mid skyline's districts: the waterfront gap here carries
 *  its own ground — a low boardwalk strip over its own water — so
 *  the opening reads as the bay's middle distance in its own
 *  right, with the far bridge and shore showing beyond it while
 *  this plane steps down around it */
const CITY_DISTRICTS_MID: KitbashDistrict[] = [
  {
    name: 'downtown',
    minLength: 850,
    maxLength: 1400,
    bases: DT_BASES,
    mids: DT_MIDS,
    roofs: DT_ROOFS,
    heightScale: 1.1,
  },
  {
    name: 'theater',
    minLength: 750,
    maxLength: 1150,
    bases: TH_BASES,
    mids: TH_MIDS,
    roofs: TH_ROOFS,
    heightScale: 1,
  },
  {
    name: 'brownstone',
    minLength: 800,
    maxLength: 1250,
    bases: BR_BASES,
    mids: BR_MIDS,
    roofs: BR_ROOFS,
    heightScale: 0.68,
  },
  {
    name: 'waterfront',
    minLength: 950,
    maxLength: 1450,
    bases: WF_BASES,
    mids: WF_MIDS,
    roofs: WF_ROOFS,
    heightScale: 0.6,
    gap: {
      minLength: 500,
      maxLength: 700,
      art: 'lm-boardwalk.png',
      water: true,
    },
  },
];

/** the near skyline's districts: the street-level town, with the
 *  park opening the foreground up and the waterfront promenade
 *  standing at the bay's edge while the traffic rolls past */
const CITY_DISTRICTS_NEAR: KitbashDistrict[] = [
  {
    name: 'downtown',
    minLength: 850,
    maxLength: 1400,
    bases: DT_BASES,
    mids: DT_MIDS,
    roofs: DT_ROOFS,
    heightScale: 1.08,
  },
  {
    name: 'theater',
    minLength: 800,
    maxLength: 1250,
    bases: TH_BASES,
    mids: TH_MIDS,
    roofs: TH_ROOFS,
    heightScale: 0.95,
  },
  {
    name: 'brownstone',
    minLength: 850,
    maxLength: 1400,
    bases: BR_BASES,
    mids: BR_MIDS,
    roofs: BR_ROOFS,
    heightScale: 0.62,
  },
  { name: 'park', minLength: 850, maxLength: 1200, strip: 'lm-park.png' },
  {
    name: 'waterfront',
    // a larger share of the near cycle than its siblings, like the
    // far plane's: two capture passes running minutes each never
    // reached the promenade at the old share — the water is a
    // place in the town, not a rumour
    minLength: 1400,
    maxLength: 2030,
    bases: WF_BASES,
    mids: WF_MIDS,
    roofs: WF_ROOFS,
    heightScale: 0.55,
    gap: {
      // tightened in v5 with the rebuilt promenade art: the gap
      // width sets the art's drawn height, and the ornate lamp is
      // built at 314 of the art's 470 pixels, so this range is
      // what holds the lamp at 133-157 scene units (a lamp beside
      // a door, not a two-storey tower)
      minLength: 760,
      maxLength: 900,
      art: 'lm-promenade.png',
      artAlt: 'lm-promenade-2.png',
      water: true,
      front: true,
    },
  },
];

/** the launch scenes, mirroring static/screensaver/manifest.json */
export const BUILTIN_SCENES: SceneDef[] = [
  {
    id: 'city',
    name: 'SoulSync City',
    background: '#150a33',
    sky: { from: '#0d0621', to: '#43257e' },
    skyDawn: { from: '#120b31', to: '#6d5ba6' },
    skyDusk: { from: '#170a38', to: '#8a4470' },
    fog: [{ after: 2, color: '#8a6fe0', alpha: 0.16, from: 0.58, to: 1 }],
    // high in the sky: with the bands' height ceilings below, the
    // disc (bottom edge at 0.15 * 1080 + 62 = 224) clears every
    // roofline the stacker can roll
    moon: { x: 0.79, y: 0.15, r: 62 },
    stars: [
      { count: 90, speed: 0.6, size: 2.4, twinkle: true },
      { count: 50, speed: 1.4, size: 3.2, twinkle: true },
    ],
    clock: true,
    haze: '#2a1a5e',
    hazeAmount: 0.78,
    street: {
      height: 66,
      speed: 16,
      lampEvery: 300,
      // the sidewalk is furnished: a newsstand here, a hot dog cart
      // there, steam curling off a vent — small street-level objects
      // at long, staggered intervals, so the street reads lived-in.
      // widths are set against the near plane's storey (a base
      // front's door runs ~55-60 units): the newsstand stands ~85
      // tall, the hydrant ~28 — the v5 pass shrank the set from
      // widths that drew the newsstand 143 and the hydrant 55, and
      // scenes.test.ts pins the drawn heights off the real art
      props: [
        { file: 'sp-newsstand.png', width: 65, every: 1500 },
        { file: 'sp-hotdog.png', width: 80, every: 1750 },
        { file: 'sp-steam.png', width: 80, every: 1300 },
        { file: 'sp-hydrant.png', width: 16, every: 950 },
        { file: 'sp-mailbox.png', width: 23, every: 1150 },
      ],
    },
    searchlights: true,
    audio: {
      wave: 'triangle',
      volume: 0.5,
      chords: [
        [220, 261.63, 329.63, 493.88],
        [174.61, 220, 261.63, 392],
        [196, 246.94, 293.66, 440],
        [164.81, 196, 246.94, 329.63],
      ],
    },
    layers: [
      {
        image: 'mountains.png',
        speed: 1,
        height: 250,
        opacity: 0.4,
        tint: '#4a3a8f',
        tintAmount: 0.4,
        anchor: 'bottom',
        depth: 0,
      },
      {
        image: 'city-horizon.png',
        speed: 1.5,
        height: 120,
        opacity: 0.5,
        tint: '#5a48a8',
        tintAmount: 0.3,
        anchor: 'bottom',
        twinkle: true,
        depth: 0.12,
      },
      {
        // the far skyline assembles itself from parts as it scrolls:
        // no strip, no tiling, and nothing mirrored, ever. the bands
        // shrank a notch in the density pass — smaller buildings,
        // more of them per screen, the frame holding more objects
        image: '',
        speed: 3,
        height: 330,
        anchor: 'bottom',
        depth: 0.25,
        kitbash: {
          bases: KB_BASES,
          mids: KB_MIDS_NO_BLADE,
          roofs: KB_ROOFS_FAR,
          minWidth: 100,
          maxWidth: 200,
          maxHeight: 520,
          signs: KB_SIGNS,
          roofWidths: KB_ROOF_WIDTHS,
          rareRoofs: KB_RARE_ROOFS,
          signature: { bases: KB_SIG_BASES, roofs: KB_SIG_ROOFS_FAR },
          // one pass of the shortened districts is the whole cycle:
          // every part of town comes back around in minutes, not
          // the better part of an hour
          cycleMin: 3400,
          districts: CITY_DISTRICTS_FAR,
        },
      },
      {
        image: '',
        speed: 7,
        height: 450,
        anchor: 'bottom',
        depth: 0.55,
        kitbash: {
          bases: KB_BASES,
          mids: KB_MIDS,
          roofs: KB_ROOFS_MID,
          minWidth: 125,
          maxWidth: 250,
          maxHeight: 700,
          signs: KB_SIGNS,
          roofWidths: KB_ROOF_WIDTHS,
          rareRoofs: KB_RARE_ROOFS,
          signature: {
            bases: KB_SIG_BASES,
            mids: ['kb-mid-09.png'],
            roofs: KB_SIG_ROOFS_MID,
          },
          cycleMin: 3200,
          districts: CITY_DISTRICTS_MID,
        },
      },
      {
        image: '',
        speed: 16,
        height: 265,
        anchor: 'bottom',
        depth: 0.9,
        kitbash: {
          bases: KB_BASES,
          mids: KB_MIDS_NO_BLADE,
          roofs: KB_ROOFS_NEAR,
          minWidth: 165,
          maxWidth: 315,
          maxHeight: 730,
          signs: KB_SIGNS,
          roofWidths: KB_ROOF_WIDTHS,
          rareRoofs: KB_RARE_ROOFS,
          signature: { bases: KB_SIG_BASES, roofs: KB_SIG_ROOFS_NEAR },
          cycleMin: 4200,
          // the promenade is a place, not a rumour: the layout
          // keeps laying passes until the waterfront's water has
          // opened up twice in the cycle, so a viewer keeps
          // arriving at the bay instead of hearing about it
          minGapSegments: 2,
          districts: CITY_DISTRICTS_NEAR,
        },
      },
    ],
    sprites: [
      {
        image: 'blimp.png',
        width: 200,
        y: 0.15,
        speed: 11,
        count: 1,
        bob: 7,
        bobSpeed: 0.25,
        flip: true,
        depth: 0.35,
        jitter: 0.4,
      },
      {
        // clouds catching the moonlight, filling the upper sky:
        // high enough that their bellies clear the rooflines the
        // stacker can roll (the mid band tops out at y 230)
        image: 'kb-cloud-01.png',
        images: [
          'kb-cloud-02.png',
          'kb-cloud-03.png',
          'kb-cloud-04.png',
          'kb-cloud-05.png',
          'kb-cloud-06.png',
          'kb-cloud-07.png',
        ],
        width: 430,
        y: 0.08,
        speed: 5,
        count: 2,
        bob: 6,
        bobSpeed: 0.18,
        opacity: 0.5,
        jitter: 0.4,
      },
      {
        image: 'kb-cloud-03.png',
        width: 280,
        y: 0.145,
        speed: 3.5,
        count: 1,
        bob: 5,
        bobSpeed: 0.15,
        opacity: 0.38,
        jitter: 0.4,
      },
      {
        // a giant lizard silhouette passing behind the far skyline:
        // pinned behind the far kitbash plane, so it shows only in
        // the gaps between far buildings, hazed almost to a rumor
        image: 'cm-lizard.png',
        width: 620,
        y: 'ground',
        groundOffset: 6,
        speed: 13,
        count: 1,
        flip: true,
        opacity: 0.85,
        layer: 1,
        depth: 0.16,
        tint: '#2a1a5e',
        tintAmount: 0.35,
        fade: true,
        spawnEveryMin: 480,
        spawnEveryMax: 900,
      },
      {
        // long-loop landmarks: one-off set pieces minutes apart,
        // riding their depth plane like part of the city
        image: 'lm-ferris.png',
        width: 760,
        y: 'ground',
        groundOffset: 0,
        speed: 3,
        count: 1,
        layer: 2,
        depth: 0.25,
        spawnEveryMin: 240,
        spawnEveryMax: 420,
      },
      {
        image: 'lm-lighthouse.png',
        width: 300,
        y: 'ground',
        groundOffset: 0,
        speed: 3,
        count: 1,
        layer: 2,
        depth: 0.25,
        spawnEveryMin: 200,
        spawnEveryMax: 380,
      },
      {
        image: 'kb-tower-01.png',
        images: ['kb-tower-02.png', 'kb-tower-03.png'],
        width: 175,
        y: 'ground',
        groundOffset: 0,
        speed: 7,
        count: 1,
        layer: 3,
        depth: 0.55,
        spawnEveryMin: 110,
        spawnEveryMax: 210,
      },
      {
        // the ape on the needle tower, swatting at his biplane: a
        // rare homage silhouette riding the mid plane like a
        // landmark, minutes between visits
        image: 'cm-ape.png',
        width: 250,
        y: 'ground',
        groundOffset: 0,
        speed: 7,
        count: 1,
        layer: 3,
        depth: 0.55,
        spawnEveryMin: 420,
        spawnEveryMax: 780,
      },
      {
        image: 'lm-stadium.png',
        width: 940,
        y: 'ground',
        groundOffset: 0,
        speed: 7,
        count: 1,
        layer: 3,
        depth: 0.55,
        spawnEveryMin: 300,
        spawnEveryMax: 540,
      },
      {
        image: 'lm-train.png',
        width: 1150,
        y: 'ground',
        groundOffset: 0,
        speed: 30,
        count: 1,
        layer: 3,
        depth: 0.55,
        spawnEveryMin: 150,
        spawnEveryMax: 300,
      },
      {
        image: 'lm-drivein.png',
        width: 820,
        y: 'ground',
        groundOffset: 0,
        speed: 16,
        count: 1,
        layer: 4,
        depth: 0.9,
        spawnEveryMin: 260,
        spawnEveryMax: 460,
      },
      {
        // the hero tower rides the mid plane (layer 3, the band that
        // scrolls at 7): in v3's seven-layer stack its number meant
        // mid-city, but v4 has five layers and 4 is the front plane,
        // which left it sliding over the near skyline at half pace
        image: 'city-tower.png',
        width: 132,
        y: 'ground',
        groundOffset: 0,
        speed: 7,
        count: 1,
        layer: 3,
        depth: 0.55,
        spawnEveryMin: 130,
        spawnEveryMax: 230,
      },
      {
        image: 'car.png',
        images: ['car-wagon.png', 'car-pickup.png', 'car-taxi.png'],
        tints: ['#43257e', '#5b3a8f', '#374a7e', '#6e3a5e', '#2f6e5e', '#7e6437'],
        tintAmount: 0.3,
        width: 82,
        y: 'ground',
        groundOffset: 46,
        speed: -118,
        count: 2,
        flip: true,
        opacity: 0.78,
        minGap: 70,
        layer: 4,
        jitter: 0.8,
      },
      {
        // movie traffic in the far lane: a gull-wing time machine, a
        // ghost-hunting wagon, a mystery van — one visitor at a time,
        // minutes apart, rolling a fresh one of the three each visit
        image: 'car-time.png',
        images: ['car-ghost.png', 'car-mystery.png'],
        width: 88,
        y: 'ground',
        groundOffset: 46,
        speed: -118,
        count: 1,
        flip: true,
        opacity: 0.78,
        tint: '#43257e',
        tintAmount: 0.25,
        layer: 4,
        jitter: 0.5,
        spawnEveryMin: 300,
        spawnEveryMax: 560,
      },
      {
        image: 'car.png',
        images: ['car-wagon.png', 'car-pickup.png', 'car-taxi.png'],
        tints: ['#b84a6e', '#3f7fbf', '#3fae7a', '#c9a227', '#7a4fd0', '#d0603a'],
        tintAmount: 0.45,
        width: 118,
        y: 'ground',
        groundOffset: 2,
        speed: 175,
        count: 3,
        flip: true,
        minGap: 50,
        layer: 4,
        jitter: 0.8,
      },
      {
        image: 'ufo.png',
        width: 170,
        y: 0.13,
        speed: 30,
        count: 1,
        bob: 5,
        bobSpeed: 0.4,
        hover: 4,
        spawnEveryMin: 240,
        spawnEveryMax: 420,
      },
      {
        image: 'superhero.png',
        width: 150,
        y: 0.22,
        speed: 340,
        flip: true,
        count: 1,
        spawnEveryMin: 420,
        spawnEveryMax: 720,
      },
      {
        image: 'balloon.png',
        width: 120,
        y: 0.3,
        speed: 9,
        count: 1,
        bob: 10,
        bobSpeed: 0.2,
        spawnEveryMin: 360,
        spawnEveryMax: 600,
      },
      {
        image: 'sleigh.png',
        width: 330,
        y: 0.18,
        speed: 120,
        flip: true,
        count: 1,
        bob: 6,
        bobSpeed: 0.5,
        holiday: 'christmas',
        spawnEveryMin: 150,
        spawnEveryMax: 260,
      },
      {
        // the plaza christmas tree: a decorated landmark that sets
        // up on the mid plane for the season, minutes between visits
        image: 'lm-tree.png',
        width: 260,
        y: 'ground',
        groundOffset: 0,
        speed: 7,
        count: 1,
        layer: 3,
        depth: 0.55,
        holiday: 'christmas',
        spawnEveryMin: 240,
        spawnEveryMax: 480,
      },
      {
        image: 'bat.png',
        width: 64,
        y: 0.16,
        speed: 130,
        count: 1,
        flutter: 30,
        holiday: 'halloween',
        spawnEveryMin: 45,
        spawnEveryMax: 100,
      },
      {
        image: 'bat.png',
        width: 48,
        y: 0.26,
        speed: -105,
        count: 1,
        flip: true,
        flutter: 24,
        holiday: 'halloween',
        spawnEveryMin: 70,
        spawnEveryMax: 140,
      },
      {
        // a sheet ghost drifting the halloween skyline, fading in
        // and out of the dark like it isn't sure it wants to haunt
        image: 'ghost.png',
        width: 92,
        y: 0.3,
        speed: 26,
        count: 1,
        bob: 14,
        bobSpeed: 0.5,
        opacity: 0.85,
        fade: true,
        holiday: 'halloween',
        spawnEveryMin: 200,
        spawnEveryMax: 380,
      },
    ],
  },

  {
    id: 'sea',
    name: 'Deep Sea',
    background: '#062a3f',
    sky: { from: '#0a4a66', to: '#041c2c' },
    haze: '#0a4a66',
    hazeAmount: 0.8,
    rays: true,
    bubbles: true,
    caustics: true,
    shimmer: true,
    motes: true,
    clock: true,
    fog: [
      { after: 1, color: '#0a4a66', alpha: 0.22, from: 0.45, to: 1 },
      { after: 2, color: '#0a4a66', alpha: 0.14, from: 0.55, to: 1 },
    ],
    audio: {
      wave: 'sine',
      volume: 0.6,
      chords: [
        [196, 246.94, 293.66, 392],
        [174.61, 220, 261.63, 349.23],
        [146.83, 220, 293.66, 440],
        [164.81, 246.94, 329.63, 392],
      ],
    },
    layers: [
      {
        // the murk stays a strip: it is atmosphere, not a place —
        // a soft dark fog band the far reef rises out of
        image: 'sea-murk.png',
        speed: 1,
        height: 560,
        opacity: 0.32,
        tint: '#041e30',
        tintAmount: 0.5,
        anchor: 'bottom',
      },
      {
        // far reef: hazed silhouettes on the deepest lane, heavily
        // graded toward the haze — shapes, not detail
        image: '',
        speed: 2,
        height: 430,
        depth: 0.1,
        anchor: 'bottom',
        reef: {
          parts: [
            'rf-rock-1.png',
            'rf-rock-2.png',
            'rf-coral-1.png',
            'rf-fan-1.png',
            'rf-kelp-1.png',
          ],
          minWidth: 280,
          maxWidth: 540,
          sway: ['rf-kelp-1.png'],
          // the stone arch is a signature: two of it in one frame
          // was the sea's loudest clone tell in the v4-07 capture
          signature: ['rf-rock-2.png'],
          tall: ['rf-kelp-1.png'],
          cycleMin: 2400,
        },
      },
      {
        // mid reef: the working reef, zoned — bright shallows, the
        // kelp forest, the fall into the abyss
        image: '',
        speed: 5,
        height: 545,
        depth: 0.5,
        anchor: 'bottom',
        reef: {
          parts: [
            'rm-fan-1.png',
            'rm-fan-2.png',
            'rm-staghorn-1.png',
            'rm-brain-1.png',
            'rm-tube-1.png',
            'rm-rock-1.png',
            'rm-rock-2.png',
            'rm-anemone-1.png',
            'rm-kelp-1.png',
            'rm-kelp-2.png',
          ],
          minWidth: 210,
          maxWidth: 430,
          sway: ['rm-kelp-1.png'],
          signature: ['rm-rock-2.png'],
          tall: ['rm-kelp-1.png', 'rm-kelp-2.png'],
          cycleMin: 3200,
          zones: [
            {
              name: 'shallows',
              minLength: 800,
              maxLength: 1250,
              light: 0.5,
              scale: 0.85,
              parts: [
                'rm-fan-2.png',
                'rm-brain-1.png',
                'rm-tube-1.png',
                'rm-rock-2.png',
                'rm-anemone-1.png',
              ],
            },
            { name: 'reef', minLength: 1000, maxLength: 1450 },
            {
              name: 'kelp forest',
              minLength: 850,
              maxLength: 1300,
              scale: 1.2,
              light: -0.1,
              density: 0.95,
              parts: ['rm-kelp-1.png', 'rm-kelp-2.png', 'rm-rock-1.png', 'rm-staghorn-1.png'],
            },
            {
              name: 'abyss',
              minLength: 800,
              maxLength: 1200,
              scale: 1.3,
              light: -0.8,
              density: 0.5,
              parts: ['rm-rock-1.png', 'rm-rock-2.png', 'rm-fan-1.png'],
            },
          ],
        },
      },
      {
        // near reef: the foreground the viewer lives in — richest
        // colour, scatter on the seabed, and the shipwreck as a
        // guaranteed place in every cycle, not a rare sprite
        image: '',
        speed: 11,
        height: 770,
        depth: 0.9,
        anchor: 'bottom',
        reef: {
          parts: [
            'rn-fan-1.png',
            'rn-staghorn-1.png',
            'rn-staghorn-2.png',
            'rn-brain-1.png',
            'rn-brain-2.png',
            'rn-tube-1.png',
            'rn-tube-2.png',
            'rn-anemone-1.png',
            'rn-anemone-2.png',
            'rn-rock-1.png',
            'rn-rock-2.png',
            'rn-kelp-1.png',
            'rw-anchor.png',
            'rw-cannon.png',
            'rw-chest.png',
            'rw-mast.png',
            'rw-wheel.png',
          ],
          scatter: ['rn-star-1.png', 'rn-shell-1.png', 'rn-urchin-1.png'],
          minWidth: 180,
          maxWidth: 400,
          signature: ['rn-tube-2.png', 'rw-chest.png'],
          sway: ['rn-kelp-1.png'],
          tall: ['rn-kelp-1.png'],
          cycleMin: 3500,
          zones: [
            {
              name: 'shallows',
              minLength: 650,
              maxLength: 1000,
              light: 0.55,
              scale: 0.85,
              parts: [
                'rn-fan-1.png',
                'rn-brain-2.png',
                'rn-tube-1.png',
                'rn-rock-2.png',
                'rn-anemone-2.png',
              ],
            },
            {
              name: 'reef',
              minLength: 850,
              maxLength: 1250,
              parts: [
                'rn-fan-1.png',
                'rn-staghorn-1.png',
                'rn-staghorn-2.png',
                'rn-brain-1.png',
                'rn-brain-2.png',
                'rn-tube-1.png',
                'rn-tube-2.png',
                'rn-anemone-1.png',
                'rn-anemone-2.png',
                'rn-rock-1.png',
                'rn-rock-2.png',
                'rn-kelp-1.png',
              ],
            },
            {
              name: 'kelp forest',
              minLength: 700,
              maxLength: 1050,
              scale: 1.25,
              light: -0.15,
              density: 0.95,
              parts: ['rn-kelp-1.png', 'rn-rock-1.png', 'rn-staghorn-1.png', 'rn-tube-2.png'],
            },
            {
              name: 'shipwreck',
              minLength: 1100,
              maxLength: 1400,
              light: -0.25,
              density: 0.8,
              parts: [
                'rw-anchor.png',
                'rw-cannon.png',
                'rw-chest.png',
                'rw-mast.png',
                'rw-wheel.png',
                'rn-rock-1.png',
              ],
              gap: { minLength: 600, maxLength: 800, art: 'sea-wreck.png' },
            },
            {
              name: 'abyss',
              minLength: 650,
              maxLength: 1000,
              scale: 1.3,
              light: -0.85,
              density: 0.45,
              parts: ['rn-rock-1.png', 'rn-rock-2.png', 'rn-brain-1.png'],
            },
          ],
        },
      },
      {
        // the front stays a strip: a near-black silhouette passing
        // closest to the camera, in front of everything
        image: 'sea-front.png',
        speed: 0.5,
        height: 330,
        opacity: 0.92,
        tint: '#020c14',
        tintAmount: 0.6,
        anchor: 'bottom',
      },
    ],
    sprites: [
      // ---- the far lane: big, slow, heavily hazed silhouettes
      // passing behind the reef. nothing from this lane ever rolls
      // in the foreground — the lanes are the depth separation
      {
        image: 'shark-a.png',
        width: 560,
        y: 0.36,
        speed: -11,
        flip: true,
        count: 1,
        opacity: 0.55,
        layer: 1,
        depth: 0.08,
        fade: true,
        spawnEveryMin: 480,
        spawnEveryMax: 780,
      },
      {
        image: 'whale-a.png',
        width: 900,
        y: 0.3,
        speed: 8,
        flip: true,
        count: 1,
        opacity: 0.4,
        layer: 1,
        depth: 0.05,
        fade: true,
        spawnEveryMin: 600,
        spawnEveryMax: 960,
      },
      {
        image: 'manta-a.png',
        width: 340,
        y: 0.34,
        speed: 16,
        count: 1,
        layer: 1,
        depth: 0.25,
        flap: 0.32,
        spawnEveryMin: 240,
        spawnEveryMax: 420,
      },
      {
        image: 'manta-b.png',
        width: 300,
        y: 0.42,
        speed: -14,
        count: 1,
        layer: 1,
        depth: 0.25,
        flap: 0.3,
        spawnEveryMin: 300,
        spawnEveryMax: 480,
      },
      {
        image: 'turtle-a.png',
        width: 250,
        y: 0.4,
        speed: 13,
        count: 1,
        layer: 1,
        depth: 0.3,
        bob: 6,
        bobSpeed: 0.3,
        wobble: 0.07,
        spawnEveryMin: 170,
        spawnEveryMax: 290,
      },
      {
        image: 'turtle-b.png',
        width: 230,
        y: 0.46,
        speed: -12,
        count: 1,
        layer: 1,
        depth: 0.3,
        bob: 6,
        bobSpeed: 0.35,
        wobble: 0.07,
        spawnEveryMin: 260,
        spawnEveryMax: 420,
      },
      // ---- the mid lane: the reef's working fish, plus the two
      // cameos — a yellow submarine on a long timer, and a diver
      // with a lamp working the wreck in the near plane
      {
        image: 'sub-1.png',
        width: 330,
        y: 0.3,
        speed: 15,
        count: 1,
        layer: 2,
        depth: 0.5,
        bob: 5,
        bobSpeed: 0.25,
        spawnEveryMin: 300,
        spawnEveryMax: 480,
      },
      {
        image: 'diver-1.png',
        width: 210,
        y: 0.62,
        speed: 9,
        count: 1,
        layer: 3,
        depth: 0.85,
        bob: 4,
        bobSpeed: 0.4,
        spawnEveryMin: 360,
        spawnEveryMax: 620,
      },
      {
        // the two jelly colourways are one species with two looks:
        // each def carries the other's art as its second look, and
        // the spawner deals looks out without repeating one on
        // screen — the v4-07 capture had the same purple jelly
        // twice in a frame, side by side, identical
        image: 'jelly-a-bell.png',
        images: ['jelly-b-bell.png'],
        underside: 'jelly-a-tentacles.png',
        undersides: ['jelly-b-tentacles.png'],
        undersideOverlap: 0.1,
        width: 110,
        y: 0.42,
        speed: 6,
        count: 2,
        opacity: 0.9,
        layer: 2,
        depth: 0.45,
        pulse: true,
      },
      {
        image: 'jelly-b-bell.png',
        images: ['jelly-a-bell.png'],
        underside: 'jelly-b-tentacles.png',
        undersides: ['jelly-a-tentacles.png'],
        undersideOverlap: 0.1,
        width: 96,
        y: 0.5,
        speed: 7,
        count: 2,
        opacity: 0.85,
        layer: 2,
        depth: 0.4,
        pulse: true,
      },
      {
        // the christmas jelly: a painterly bell in a santa hat,
        // back for the season (the v3 sea had one; the v4 rebuild
        // dropped it and the review noticed)
        image: 'jelly-c-bell.png',
        underside: 'jelly-c-tentacles.png',
        undersideOverlap: 0.1,
        holiday: 'christmas',
        width: 104,
        y: 0.46,
        speed: 6,
        count: 1,
        opacity: 0.9,
        layer: 2,
        depth: 0.42,
        pulse: true,
      },
      {
        // the bait school: one shimmering entity on a sine ribbon
        // (schoolOf fish), never a grid of clones
        image: 'bait-1.png',
        schoolOf: 26,
        width: 34,
        y: 0.34,
        speed: -30,
        count: 1,
        opacity: 0.95,
        layer: 2,
        depth: 0.35,
      },
      {
        // the blue tang that falls in with the school when it passes
        image: 'tang-blue.png',
        width: 64,
        y: 0.34,
        speed: 18,
        count: 1,
        layer: 2,
        depth: 0.55,
        swim: 4,
        behavior: 'school',
      },
      {
        image: 'angel-1.png',
        width: 120,
        y: 0.4,
        speed: 12,
        count: 1,
        layer: 2,
        depth: 0.55,
        swim: 5,
      },
      {
        image: 'angel-2.png',
        width: 115,
        y: 0.48,
        speed: -11,
        count: 1,
        layer: 2,
        depth: 0.6,
        swim: 5,
      },
      {
        // two tangs, two individuals: the second look is a
        // golden-orange fish with a tail spot, and the spawner
        // keeps simultaneous tangs from wearing the same look
        image: 'tang-yellow.png',
        images: ['tang-yellow-2.png'],
        width: 78,
        y: 0.44,
        speed: 16,
        count: 2,
        layer: 2,
        depth: 0.6,
        swim: 5,
        variance: 1,
      },
      {
        image: 'bfly-1.png',
        width: 100,
        y: 0.38,
        speed: -10,
        count: 1,
        layer: 2,
        depth: 0.6,
        swim: 4,
      },
      {
        image: 'grouper-1.png',
        width: 210,
        y: 0.55,
        speed: 8,
        count: 1,
        layer: 2,
        depth: 0.65,
        swim: 3,
      },
      {
        image: 'reeffish-1.png',
        images: ['reeffish-2.png', 'reeffish-3.png'],
        width: 74,
        y: 0.5,
        speed: 17,
        count: 3,
        layer: 2,
        depth: 0.65,
        swim: 5,
        variance: 1,
      },
      {
        image: 'needle-1.png',
        width: 190,
        y: 0.3,
        speed: 26,
        count: 1,
        layer: 2,
        depth: 0.5,
        swim: 3,
      },
      {
        image: 'puffer-1.png',
        width: 84,
        y: 0.52,
        speed: 9,
        count: 1,
        layer: 2,
        depth: 0.7,
        swim: 3,
        bob: 3,
      },
      {
        image: 'puffer-2.png',
        width: 88,
        y: 0.58,
        speed: -8,
        count: 1,
        layer: 2,
        depth: 0.7,
        swim: 3,
        bob: 3,
      },
      // ---- the residents: foreground life that lives somewhere.
      // clownfish hover at their anemones, seahorses cling by the
      // coral, the crab and shrimp work the seabed — none of them
      // free-swim across the screen
      {
        image: 'rn-anemone-1.png',
        width: 190,
        speed: 0,
        count: 1,
        x: 0.3,
        y: 'ground',
        layer: 3,
        depth: 0.95,
      },
      {
        image: 'clown-1.png',
        width: 44,
        x: 0.3,
        y: 'ground',
        groundOffset: 120,
        speed: 0,
        count: 2,
        layer: 3,
        depth: 0.95,
        behavior: 'dart',
        dartRange: 60,
      },
      {
        image: 'rn-anemone-2.png',
        width: 175,
        speed: 0,
        count: 1,
        x: 0.68,
        y: 'ground',
        layer: 3,
        depth: 0.95,
      },
      {
        image: 'clown-2.png',
        width: 46,
        x: 0.68,
        y: 'ground',
        groundOffset: 95,
        speed: 0,
        count: 1,
        layer: 3,
        depth: 0.95,
        behavior: 'dart',
        dartRange: 55,
      },
      {
        image: 'seahorse-1.png',
        width: 54,
        speed: 0,
        count: 1,
        x: 0.45,
        y: 'ground',
        groundOffset: 26,
        layer: 3,
        depth: 0.95,
        wobble: 0.05,
      },
      {
        image: 'seahorse-2.png',
        width: 58,
        speed: 0,
        count: 1,
        x: 0.78,
        y: 'ground',
        groundOffset: 30,
        layer: 3,
        depth: 0.95,
        wobble: 0.05,
      },
      {
        image: 'crab-1.png',
        width: 120,
        speed: 0,
        count: 1,
        x: 0.52,
        y: 'ground',
        layer: 3,
        depth: 0.95,
      },
      {
        image: 'shrimp-1.png',
        width: 64,
        speed: 0,
        count: 1,
        x: 0.58,
        y: 'ground',
        layer: 3,
        depth: 0.95,
      },
    ],
  },
  {
    id: 'voyage',
    name: 'Starfield Voyage',
    background: '#04040f',
    sky: { from: '#050514', to: '#0d1030' },
    shootingStars: true,
    starBand: true,
    motes: true,
    clock: true,
    // the far cast melts toward this deep indigo by depth, the same
    // grade the city and the sea take toward their hazes
    haze: '#181838',
    hazeAmount: 0.65,
    audio: {
      wave: 'sine',
      volume: 0.5,
      chords: [
        [220, 329.63, 440, 554.37],
        [196, 293.66, 392, 493.88],
        [174.61, 261.63, 349.23, 440],
        [146.83, 220, 293.66, 369.99],
      ],
    },
    stars: [
      { count: 140, speed: 4, size: 1.5, twinkle: true },
      { count: 90, speed: 10, size: 2.2, twinkle: true },
      { count: 40, speed: 22, size: 3, twinkle: false },
    ],
    layers: [
      // the backdrop: one wide painterly panorama, offset-healed
      // at the wrap so its left edge continues its right — the
      // earlier cycle of three unrelated nebulas tiled in turn
      // could never read as one sky, and its joins showed
      {
        image: 'nebula.jpg',
        speed: 1.2,
        height: 1080,
        opacity: 0.92,
        anchor: 'top',
      },
      // the far plane: the journey itself. regions roll past in
      // shuffled passes — nebula field, the ringed giant's long
      // dwell, the belt, the station, the deep field — each with
      // its own pool and its own mood washing over the backdrop
      {
        image: '',
        speed: 5.2,
        height: 1080,
        anchor: 'top',
        depth: 0.15,
        field: {
          parts: [
            'vf-cloud-1.png',
            'vf-cloud-2.png',
            'vf-cloud-3.png',
            'vf-cloud-4.png',
            'vf-galaxy-1.png',
            'vf-galaxy-2.png',
            'vf-moon-1.png',
            'vf-moon-2.png',
            'vf-moon-3.png',
            'vm-rock-1.png',
            'vm-rock-2.png',
            'vm-rock-3.png',
            'vm-rock-4.png',
            'vm-rock-5.png',
            'vm-rock-6.png',
            'vm-rock-7.png',
            'vm-rock-8.png',
          ],
          minWidth: 240,
          maxWidth: 560,
          bandTop: 0.05,
          bandBottom: 0.95,
          cycleMin: 3400,
          signature: ['vf-galaxy-1.png', 'vf-galaxy-2.png'],
          regions: [
            {
              name: 'nebula',
              minLength: 500,
              maxLength: 680,
              parts: [
                'vf-cloud-1.png',
                'vf-cloud-2.png',
                'vf-cloud-3.png',
                'vf-cloud-4.png',
                'vf-galaxy-2.png',
              ],
              light: 0.25,
              tint: '#5a3fae',
              density: 0.8,
            },
            {
              name: 'giant',
              minLength: 1250,
              maxLength: 1500,
              parts: ['vf-moon-1.png', 'vf-moon-3.png', 'vf-cloud-2.png'],
              light: 0.05,
              tint: '#7a5fc0',
              density: 0.5,
              gap: {
                minLength: 980,
                maxLength: 1180,
                art: 'vf-giant.png',
                y: 0.44,
              },
            },
            {
              name: 'belt',
              minLength: 520,
              maxLength: 700,
              parts: [
                'vm-rock-1.png',
                'vm-rock-2.png',
                'vm-rock-3.png',
                'vm-rock-4.png',
                'vm-rock-5.png',
                'vm-rock-6.png',
                'vm-rock-7.png',
                'vm-rock-8.png',
                'vf-moon-3.png',
              ],
              light: -0.05,
              tint: '#8a6a4a',
              density: 0.85,
            },
            {
              name: 'station',
              minLength: 1080,
              maxLength: 1280,
              parts: ['vf-cloud-4.png', 'vf-galaxy-2.png', 'vf-moon-2.png'],
              light: 0,
              tint: '#3f6aae',
              density: 0.45,
              gap: {
                minLength: 820,
                maxLength: 980,
                art: 'vf-station.png',
                y: 0.42,
                beacons: [
                  { x: 0.42, y: 0.14, color: '#ff5d5d' },
                  { x: 0.07, y: 0.55 },
                  { x: 0.94, y: 0.38 },
                  { x: 0.47, y: 0.42, color: '#7bf1a8' },
                ],
              },
            },
            {
              name: 'deep',
              // a bigger share of the far cycle than its siblings:
              // at the old share the black hole effectively never
              // came around inside a viewing session
              minLength: 1620,
              maxLength: 1950,
              parts: ['vf-galaxy-1.png', 'vf-galaxy-2.png', 'vf-cloud-3.png'],
              light: -0.75,
              tint: '#1a2450',
              density: 0.3,
              gap: {
                minLength: 860,
                maxLength: 1020,
                art: 'vf-blackhole.png',
                y: 0.46,
              },
            },
          ],
        },
      },
      // the mid plane: the same journey at a nearer, faster plane —
      // wisps and moonlets in the nebula, the giant's escort rocks,
      // the belt itself dense and tumbling, station debris, and the
      // deep field's sparse dark edge
      {
        image: '',
        speed: 9.5,
        height: 1080,
        anchor: 'top',
        depth: 0.55,
        field: {
          parts: [
            'vm-rock-1.png',
            'vm-rock-2.png',
            'vm-rock-3.png',
            'vm-rock-4.png',
            'vm-rock-5.png',
            'vm-rock-6.png',
            'vm-rock-7.png',
            'vm-rock-8.png',
            'vm-wisp-1.png',
            'vm-wisp-2.png',
            'vm-moonlet-1.png',
            'vm-debris-1.png',
            'vm-pod-1.png',
          ],
          minWidth: 80,
          maxWidth: 260,
          bandTop: 0.06,
          bandBottom: 0.94,
          cycleMin: 3200,
          signature: ['vm-pod-1.png'],
          spin: [
            'vm-rock-1.png',
            'vm-rock-2.png',
            'vm-rock-3.png',
            'vm-rock-4.png',
            'vm-rock-5.png',
            'vm-rock-6.png',
            'vm-rock-7.png',
            'vm-rock-8.png',
            'vm-debris-1.png',
          ],
          additive: ['vm-wisp-1.png', 'vm-wisp-2.png'],
          regions: [
            {
              name: 'nebula',
              minLength: 560,
              maxLength: 720,
              parts: ['vm-wisp-1.png', 'vm-wisp-2.png', 'vm-moonlet-1.png'],
              light: 0.2,
              tint: '#5a3fae',
              density: 0.55,
            },
            {
              name: 'giant',
              minLength: 620,
              maxLength: 780,
              parts: ['vm-moonlet-1.png', 'vm-rock-3.png', 'vm-wisp-1.png', 'vm-wisp-2.png'],
              light: 0.05,
              tint: '#7a5fc0',
              density: 0.5,
            },
            {
              name: 'belt',
              minLength: 640,
              maxLength: 820,
              parts: [
                'vm-rock-1.png',
                'vm-rock-2.png',
                'vm-rock-3.png',
                'vm-rock-4.png',
                'vm-rock-5.png',
                'vm-rock-6.png',
                'vm-rock-7.png',
                'vm-rock-8.png',
              ],
              scale: 1.05,
              light: -0.05,
              tint: '#8a6a4a',
              density: 0.95,
            },
            {
              name: 'station',
              minLength: 600,
              maxLength: 760,
              parts: ['vm-debris-1.png', 'vm-pod-1.png', 'vm-rock-2.png'],
              light: 0,
              tint: '#3f6aae',
              density: 0.5,
            },
            {
              name: 'deep',
              minLength: 600,
              maxLength: 760,
              parts: ['vm-rock-3.png', 'vm-wisp-1.png', 'vm-wisp-2.png'],
              light: -0.6,
              tint: '#1a2450',
              density: 0.25,
            },
          ],
        },
      },
    ],
    sprites: [
      {
        // the comet: a bright head and a long painted tail, crossing
        // the mid plane head-first on its own long timer, on top of
        // the engine's quick shooting stars
        image: 'sp-comet.png',
        width: 460,
        y: 0.3,
        speed: -34,
        count: 1,
        bob: 3,
        bobSpeed: 0.3,
        layer: 2,
        depth: 0.55,
        spawnEveryMin: 140,
        spawnEveryMax: 280,
      },
      {
        // the probe: deep and slow, far behind the journey, its
        // beacon blinking as it passes
        image: 'sp-probe.png',
        width: 160,
        y: 0.13,
        speed: 15,
        count: 1,
        blink: true,
        spin: 0.05,
        layer: 0,
        depth: 0.3,
        spawnEveryMin: 200,
        spawnEveryMax: 380,
      },
      {
        // the retro rocket: a homage cruiser on the mid plane,
        // nose flipped to its rightward run
        image: 'sp-rocket.png',
        width: 180,
        y: 0.36,
        speed: 30,
        count: 1,
        bob: 4,
        bobSpeed: 0.4,
        flip: true,
        layer: 1,
        depth: 0.65,
        spawnEveryMin: 300,
        spawnEveryMax: 540,
      },
      {
        // station traffic: a small shuttle crossing the mid plane
        image: 'sp-shuttle.png',
        width: 130,
        y: 0.6,
        speed: 44,
        count: 1,
        flip: true,
        layer: 1,
        depth: 0.6,
        spawnEveryMin: 280,
        spawnEveryMax: 480,
      },
      {
        // the astronaut: a lone drifter on a tether, tumbling
        // slowly through the front pass, rare and unhurried
        image: 'sp-astro.png',
        width: 105,
        y: 0.55,
        speed: 7,
        count: 1,
        bob: 8,
        bobSpeed: 0.25,
        spin: 0.22,
        depth: 0.6,
        spawnEveryMin: 260,
        spawnEveryMax: 460,
      },
      {
        // the derelict: a dead satellite tumbling through the
        // foreground, fading in and out of the dark at the edges
        image: 'sp-derelict.png',
        width: 250,
        y: 0.22,
        speed: 9,
        count: 1,
        fade: true,
        spin: 0.1,
        tint: '#10101e',
        tintAmount: 0.25,
        spawnEveryMin: 260,
        spawnEveryMax: 460,
      },
      {
        // the moon limb: now and then the curve of a huge dark
        // moon crosses the bottom of the frame, a foreground edge
        // the journey slides behind
        image: 'vf-moon-1.png',
        width: 760,
        y: 1.06,
        speed: 4.5,
        count: 1,
        fade: true,
        tint: '#0c0c1c',
        tintAmount: 0.35,
        spawnEveryMin: 320,
        spawnEveryMax: 560,
      },
      {
        // foreground asteroids: big tumbling rocks that drift
        // across the front of the frame now and then, fading in
        // and out at the edges so they never pop. no layer pin:
        // they ride the front pass, listed last so they cross in
        // front of everything
        image: 'vm-rock-3.png',
        images: [
          'vm-rock-1.png',
          'vm-rock-2.png',
          'vm-rock-4.png',
          'vm-rock-5.png',
          'vm-rock-6.png',
          'vm-rock-7.png',
          'vm-rock-8.png',
        ],
        width: 230,
        y: 0.68,
        speed: 13,
        count: 1,
        fade: true,
        spin: 0.25,
        tint: '#141428',
        tintAmount: 0.3,
        variance: 0.6,
        spawnEveryMin: 240,
        spawnEveryMax: 460,
      },
    ],
  },
];

const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const isStr = (v: unknown): v is string => typeof v === 'string' && v.length > 0;

/**
 * colors the engine does math on (sky blends, fog and glow gradients,
 * depth tints) must be strict #rrggbb: anything else parses to NaN in
 * the hex helpers, and a NaN gradient stop throws inside the frame
 * loop. a color that fails this is dropped at the cleaning layer, so
 * junk in a hand-edited manifest degrades the scene, never freezes it.
 */
const isHex = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v);

/** the scene backdrop only ever fills, so the short #rgb form is fine */
const isBackdrop = (v: unknown): v is string =>
  typeof v === 'string' && /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(v);

/** sane ceilings, comfortably above anything the shipped scenes use */
export const MAX_SPRITE_COUNT = 64;
export const MAX_STAR_COUNT = 2000;
export const MAX_GLOW_POINTS = 256;
/** per-instance art/tint cycles stay short: variety, not a slideshow */
export const MAX_SPRITE_ART = 8;

/**
 * a manifest is data anyone could hand-edit, so every entry is cleaned
 * field by field: a bad layer or sprite drops out, a bad optional drops
 * off its scene, and a scene left with no layers drops entirely. what
 * survives is always safe to render and to make sound from — the saver
 * degrades, it never blanks.
 */
function cleanGlow(v: unknown): LayerGlow | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const g = v as LayerGlow;
  if (!Array.isArray(g.points) || !g.points.length || !g.points.every(isNum)) return undefined;
  if (!isNum(g.y) || !isNum(g.radius) || g.radius <= 0) return undefined;
  if (!isHex(g.color) || !isNum(g.alpha)) return undefined;
  return {
    points: g.points.slice(0, MAX_GLOW_POINTS),
    y: g.y,
    radius: g.radius,
    color: g.color,
    alpha: g.alpha,
  };
}

function cleanFog(v: unknown): SceneFog | null {
  if (!v || typeof v !== 'object') return null;
  const f = v as SceneFog;
  if (!isNum(f.after) || !isHex(f.color) || !isNum(f.alpha)) return null;
  if (!isNum(f.from) || !isNum(f.to)) return null;
  return {
    after: Math.floor(f.after),
    color: f.color,
    alpha: f.alpha,
    from: f.from,
    to: f.to,
  };
}

/** part pools stay generous but bounded: variety, not a slideshow */
export const MAX_KITBASH_PARTS = 40;

/**
 * no scene dimension may run away: a hand-edited manifest carrying a
 * width or height in the millions would hand the renderer non-finite
 * gradient coordinates, and a NaN gradient stop throws inside the
 * frame loop. dimensions clamp to a ceiling far above anything the
 * shipped scenes use, so junk degrades the picture, never the saver.
 */
export const MAX_SCENE_DIM = 8192;

/** a sign is a word or two; anything longer is not a sign */
export const MAX_SIGN_TEXT = 16;

function cleanSigns(v: unknown): KitbashSign[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: KitbashSign[] = [];
  for (const raw of v) {
    if (!raw || typeof raw !== 'object') continue;
    const s = raw as KitbashSign;
    if (!isStr(s.file) || !isStr(s.text) || s.text.length < 1 || s.text.length > MAX_SIGN_TEXT) {
      continue;
    }
    const sign: KitbashSign = { file: s.file, text: s.text };
    if (isHex(s.color)) sign.color = s.color;
    if (isNum(s.y)) sign.y = Math.min(1, Math.max(0, s.y));
    if (isNum(s.size)) sign.size = Math.min(0.5, Math.max(0.02, s.size));
    out.push(sign);
    if (out.length >= MAX_KITBASH_PARTS) break;
  }
  return out.length ? out : undefined;
}

/** width caps name pool files and carry a sane fraction; the rest drops */
function cleanRoofWidths(v: unknown): KitbashRoofWidth[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: KitbashRoofWidth[] = [];
  for (const raw of v) {
    if (!raw || typeof raw !== 'object') continue;
    const r = raw as KitbashRoofWidth;
    if (!isStr(r.file) || !isNum(r.frac)) continue;
    out.push({ file: r.file, frac: Math.min(1, Math.max(0.2, r.frac)) });
    if (out.length >= MAX_KITBASH_PARTS) break;
  }
  return out.length ? out : undefined;
}

/** signature lists name pool files; anything not a string drops off */
function cleanSignature(v: unknown): KitbashSignature | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const s = v as KitbashSignature;
  const out: KitbashSignature = {};
  for (const kind of ['bases', 'mids', 'roofs'] as const) {
    if (Array.isArray(s[kind])) {
      const files = s[kind].filter(isStr).slice(0, MAX_KITBASH_PARTS);
      if (files.length) out[kind] = files;
    }
  }
  return Object.keys(out).length ? out : undefined;
}

/** a skyline only holds so many parts of town */
export const MAX_DISTRICTS = 8;

/**
 * a gap shorter than this is not a place, it is a rounding error —
 * and a manifest full of near-zero stretches can keep the cycle
 * builder laying out slivers until the scene hangs, so the floor
 * is a hang guard as much as a design rule
 */
export const MIN_GAP_LENGTH = 250;

/** a district stretch shorter than this is a hang risk, not a district */
export const MIN_DISTRICT_LENGTH = 100;

function cleanGap(v: unknown): KitbashGap | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const g = v as KitbashGap;
  if (!isNum(g.minLength) || !isNum(g.maxLength) || g.minLength <= 0 || g.maxLength < g.minLength) {
    return undefined;
  }
  const minLength = Math.min(Math.max(g.minLength, MIN_GAP_LENGTH), MAX_SCENE_DIM);
  const out: KitbashGap = {
    minLength,
    maxLength: Math.min(Math.max(g.maxLength, minLength), MAX_SCENE_DIM),
  };
  if (isStr(g.art)) out.art = g.art;
  if (isStr(g.artAlt)) out.artAlt = g.artAlt;
  if (isStr(g.backArt)) out.backArt = g.backArt;
  if (g.water === true) out.water = true;
  if (g.front === true) out.front = true;
  return out;
}

function cleanDistricts(v: unknown): KitbashDistrict[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: KitbashDistrict[] = [];
  for (const raw of v) {
    if (!raw || typeof raw !== 'object') continue;
    const d = raw as KitbashDistrict;
    if (!isStr(d.name)) continue;
    if (
      !isNum(d.minLength) ||
      !isNum(d.maxLength) ||
      d.minLength <= 0 ||
      d.maxLength < d.minLength
    ) {
      continue;
    }
    const minLength = Math.min(Math.max(d.minLength, MIN_DISTRICT_LENGTH), MAX_SCENE_DIM);
    const district: KitbashDistrict = {
      name: d.name,
      minLength,
      maxLength: Math.min(Math.max(d.maxLength, minLength), MAX_SCENE_DIM),
    };
    for (const kind of ['bases', 'mids', 'roofs'] as const) {
      if (Array.isArray(d[kind])) {
        const files = d[kind].filter(isStr).slice(0, MAX_KITBASH_PARTS);
        if (files.length) district[kind] = files;
      }
    }
    if (isNum(d.heightScale)) {
      district.heightScale = Math.min(1.6, Math.max(0.3, d.heightScale));
    }
    if (isStr(d.strip)) district.strip = d.strip;
    const gap = cleanGap(d.gap);
    if (gap) district.gap = gap;
    out.push(district);
    if (out.length >= MAX_DISTRICTS) break;
  }
  return out.length ? out : undefined;
}

function cleanKitbash(v: unknown): KitbashDef | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const k = v as KitbashDef;
  if (!Array.isArray(k.bases) || !Array.isArray(k.mids) || !Array.isArray(k.roofs)) {
    return undefined;
  }
  const bases = k.bases.filter(isStr).slice(0, MAX_KITBASH_PARTS);
  const mids = k.mids.filter(isStr).slice(0, MAX_KITBASH_PARTS);
  const roofs = k.roofs.filter(isStr).slice(0, MAX_KITBASH_PARTS);
  if (!bases.length || !mids.length || !roofs.length) return undefined;
  if (!isNum(k.minWidth) || !isNum(k.maxWidth) || k.minWidth <= 0 || k.maxWidth < k.minWidth) {
    return undefined;
  }
  const out: KitbashDef = {
    bases,
    mids,
    roofs,
    minWidth: Math.min(k.minWidth, MAX_SCENE_DIM),
    maxWidth: Math.min(k.maxWidth, MAX_SCENE_DIM),
  };
  if (isNum(k.maxHeight) && k.maxHeight > 0) {
    out.maxHeight = Math.min(k.maxHeight, MAX_SCENE_DIM);
  }
  if (isNum(k.cycleMin) && k.cycleMin > 0) {
    out.cycleMin = Math.min(k.cycleMin, MAX_SCENE_DIM);
  }
  if (isNum(k.minGapSegments) && k.minGapSegments > 0) {
    // a recurrence demand is a small number of places, never a
    // licence to lay out passes all night
    out.minGapSegments = Math.min(4, Math.floor(k.minGapSegments));
  }
  const signs = cleanSigns(k.signs);
  if (signs) out.signs = signs;
  const roofWidths = cleanRoofWidths(k.roofWidths);
  if (roofWidths) out.roofWidths = roofWidths;
  if (Array.isArray(k.rareRoofs)) {
    const rare = k.rareRoofs.filter(isStr).slice(0, MAX_KITBASH_PARTS);
    if (rare.length) out.rareRoofs = rare;
  }
  const signature = cleanSignature(k.signature);
  if (signature) out.signature = signature;
  const districts = cleanDistricts(k.districts);
  if (districts) out.districts = districts;
  return out;
}

/** a reef only holds so many kinds of seabed part */
export const MAX_REEF_PARTS = 48;

/** zones obey the district floors: a sliver stretch is a hang risk */
function cleanReefZones(v: unknown): ReefZone[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: ReefZone[] = [];
  for (const raw of v) {
    if (!raw || typeof raw !== 'object') continue;
    const d = raw as ReefZone;
    if (!isStr(d.name)) continue;
    if (
      !isNum(d.minLength) ||
      !isNum(d.maxLength) ||
      d.minLength <= 0 ||
      d.maxLength < d.minLength
    ) {
      continue;
    }
    const minLength = Math.min(Math.max(d.minLength, MIN_DISTRICT_LENGTH), MAX_SCENE_DIM);
    const zone: ReefZone = {
      name: d.name,
      minLength,
      maxLength: Math.min(Math.max(d.maxLength, minLength), MAX_SCENE_DIM),
    };
    if (Array.isArray(d.parts)) {
      const files = d.parts.filter(isStr).slice(0, MAX_REEF_PARTS);
      if (files.length) zone.parts = files;
    }
    if (isNum(d.scale)) zone.scale = Math.min(1.8, Math.max(0.4, d.scale));
    if (isNum(d.light)) zone.light = Math.min(1, Math.max(-1, d.light));
    if (isNum(d.density)) zone.density = Math.min(1, Math.max(0.1, d.density));
    if (isStr(d.strip)) zone.strip = d.strip;
    const gap = cleanGap(d.gap);
    if (gap) zone.gap = gap;
    out.push(zone);
    if (out.length >= MAX_DISTRICTS) break;
  }
  return out.length ? out : undefined;
}

/**
 * the narrowest reef cluster the cleaner lets through: below this a
 * manifest can ask the builder for sliver clusters by the thousand
 * and keep it laying them out until the scene hangs — the floor is
 * a hang guard as much as a design rule (the kitbash districts got
 * theirs for the same reason)
 */
export const MIN_REEF_WIDTH = 40;

function cleanReef(v: unknown): ReefDef | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const r = v as ReefDef;
  if (!Array.isArray(r.parts)) return undefined;
  const parts = r.parts.filter(isStr).slice(0, MAX_REEF_PARTS);
  if (!parts.length) return undefined;
  if (!isNum(r.minWidth) || !isNum(r.maxWidth) || r.minWidth <= 0 || r.maxWidth < r.minWidth) {
    return undefined;
  }
  const minWidth = Math.min(Math.max(r.minWidth, MIN_REEF_WIDTH), MAX_SCENE_DIM);
  const out: ReefDef = {
    parts,
    minWidth,
    maxWidth: Math.min(Math.max(r.maxWidth, minWidth), MAX_SCENE_DIM),
  };
  if (Array.isArray(r.scatter)) {
    const scatter = r.scatter.filter(isStr).slice(0, MAX_REEF_PARTS);
    if (scatter.length) out.scatter = scatter;
  }
  const zones = cleanReefZones(r.zones);
  if (zones) out.zones = zones;
  if (Array.isArray(r.signature)) {
    const signature = r.signature.filter(isStr).slice(0, MAX_REEF_PARTS);
    if (signature.length) out.signature = signature;
  }
  if (Array.isArray(r.sway)) {
    const sway = r.sway.filter(isStr).slice(0, MAX_REEF_PARTS);
    if (sway.length) out.sway = sway;
  }
  if (Array.isArray(r.tall)) {
    const tall = r.tall.filter((p) => isStr(p) && parts.includes(p)).slice(0, MAX_REEF_PARTS);
    if (tall.length) out.tall = tall;
  }
  if (isNum(r.cycleMin) && r.cycleMin > 0) {
    out.cycleMin = Math.min(r.cycleMin, MAX_SCENE_DIM);
  }
  return out;
}

/** a field only holds so many kinds of floating part */
export const MAX_FIELD_PARTS = 48;

/** a hero only carries so many blinking lights */
export const MAX_BEACONS = 12;

/**
 * the narrowest field part the cleaner lets through: the reef's
 * sliver lesson, learned a scene earlier — below this a manifest
 * can ask the builder for sliver parts by the thousand and keep it
 * laying them out until the scene hangs
 */
export const MIN_FIELD_WIDTH = 40;

function cleanFieldGap(v: unknown): FieldGap | undefined {
  const gap = cleanGap(v);
  if (!gap) return undefined;
  const g = v as FieldGap;
  const out: FieldGap = { ...gap };
  if (isNum(g.y)) out.y = Math.min(1.2, Math.max(-0.2, g.y));
  if (Array.isArray(g.beacons)) {
    const beacons: FieldBeacon[] = [];
    for (const raw of g.beacons) {
      if (!raw || typeof raw !== 'object') continue;
      const b = raw as FieldBeacon;
      if (!isNum(b.x) || !isNum(b.y)) continue;
      const beacon: FieldBeacon = {
        x: Math.min(1, Math.max(0, b.x)),
        y: Math.min(1, Math.max(0, b.y)),
      };
      if (isHex(b.color)) beacon.color = b.color;
      beacons.push(beacon);
      if (beacons.length >= MAX_BEACONS) break;
    }
    if (beacons.length) out.beacons = beacons;
  }
  return out;
}

/** regions obey the district floors: a sliver stretch is a hang risk */
function cleanFieldRegions(v: unknown): FieldRegion[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: FieldRegion[] = [];
  for (const raw of v) {
    if (!raw || typeof raw !== 'object') continue;
    const d = raw as FieldRegion;
    if (!isStr(d.name)) continue;
    if (
      !isNum(d.minLength) ||
      !isNum(d.maxLength) ||
      d.minLength <= 0 ||
      d.maxLength < d.minLength
    ) {
      continue;
    }
    const minLength = Math.min(Math.max(d.minLength, MIN_DISTRICT_LENGTH), MAX_SCENE_DIM);
    const region: FieldRegion = {
      name: d.name,
      minLength,
      maxLength: Math.min(Math.max(d.maxLength, minLength), MAX_SCENE_DIM),
    };
    if (Array.isArray(d.parts)) {
      const files = d.parts.filter(isStr).slice(0, MAX_FIELD_PARTS);
      if (files.length) region.parts = files;
    }
    if (isNum(d.scale)) region.scale = Math.min(1.8, Math.max(0.4, d.scale));
    if (isNum(d.light)) region.light = Math.min(1, Math.max(-1, d.light));
    if (isNum(d.density)) region.density = Math.min(1, Math.max(0.05, d.density));
    if (isHex(d.tint)) region.tint = d.tint;
    const gap = cleanFieldGap(d.gap);
    if (gap) region.gap = gap;
    out.push(region);
    if (out.length >= MAX_DISTRICTS) break;
  }
  return out.length ? out : undefined;
}

function cleanField(v: unknown): FieldDef | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const f = v as FieldDef;
  if (!Array.isArray(f.parts)) return undefined;
  const parts = f.parts.filter(isStr).slice(0, MAX_FIELD_PARTS);
  if (!parts.length) return undefined;
  if (!isNum(f.minWidth) || !isNum(f.maxWidth) || f.minWidth <= 0 || f.maxWidth < f.minWidth) {
    return undefined;
  }
  const minWidth = Math.min(Math.max(f.minWidth, MIN_FIELD_WIDTH), MAX_SCENE_DIM);
  const out: FieldDef = {
    parts,
    minWidth,
    maxWidth: Math.min(Math.max(f.maxWidth, minWidth), MAX_SCENE_DIM),
  };
  // the band survives only as a sane pair: a crossed or sliver band
  // drops off and the engine floats the parts across the full frame
  if (
    isNum(f.bandTop) &&
    isNum(f.bandBottom) &&
    f.bandTop >= 0 &&
    f.bandBottom <= 1 &&
    f.bandBottom - f.bandTop >= 0.1
  ) {
    out.bandTop = f.bandTop;
    out.bandBottom = f.bandBottom;
  }
  const regions = cleanFieldRegions(f.regions);
  if (regions) out.regions = regions;
  if (Array.isArray(f.signature)) {
    const signature = f.signature.filter(isStr).slice(0, MAX_FIELD_PARTS);
    if (signature.length) out.signature = signature;
  }
  if (Array.isArray(f.spin)) {
    const spin = f.spin.filter((p) => isStr(p) && parts.includes(p)).slice(0, MAX_FIELD_PARTS);
    if (spin.length) out.spin = spin;
  }
  if (Array.isArray(f.additive)) {
    const additive = f.additive
      .filter((p) => isStr(p) && parts.includes(p))
      .slice(0, MAX_FIELD_PARTS);
    if (additive.length) out.additive = additive;
  }
  if (isNum(f.cycleMin) && f.cycleMin > 0) {
    out.cycleMin = Math.min(f.cycleMin, MAX_SCENE_DIM);
  }
  return out;
}

/** the sidewalk only holds so much furniture */
export const MAX_STREET_PROPS = 8;

function cleanStreet(v: unknown): SceneStreet | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const s = v as SceneStreet;
  if (!isNum(s.height) || s.height <= 0 || !isNum(s.speed)) return undefined;
  const out: SceneStreet = {
    height: Math.min(s.height, MAX_SCENE_DIM),
    speed: s.speed,
  };
  if (isNum(s.lampEvery) && s.lampEvery > 0) out.lampEvery = s.lampEvery;
  if (Array.isArray(s.props)) {
    const props: StreetProp[] = [];
    for (const raw of s.props) {
      if (!raw || typeof raw !== 'object') continue;
      const p = raw as StreetProp;
      if (!isStr(p.file) || !isNum(p.width) || p.width <= 0) continue;
      if (!isNum(p.every) || p.every <= 0) continue;
      props.push({
        file: p.file,
        width: Math.min(p.width, MAX_SCENE_DIM),
        every: Math.min(p.every, MAX_SCENE_DIM),
      });
      if (props.length >= MAX_STREET_PROPS) break;
    }
    if (props.length) out.props = props;
  }
  return out;
}

function cleanLayer(v: unknown): SceneLayer | null {
  if (!v || typeof v !== 'object') return null;
  const l = v as SceneLayer;
  if (!isNum(l.speed) || !isNum(l.height) || l.height <= 0) return null;
  const kitbash = cleanKitbash(l.kitbash);
  const reef = cleanReef(l.reef);
  const field = cleanField(l.field);
  // a plain strip needs its art; an assembled layer makes its own
  if (!kitbash && !reef && !field && !isStr(l.image)) return null;
  const out: SceneLayer = {
    image: isStr(l.image) ? l.image : '',
    speed: l.speed,
    height: Math.min(l.height, MAX_SCENE_DIM),
  };
  if (isNum(l.opacity)) out.opacity = l.opacity;
  if (isHex(l.tint)) out.tint = l.tint;
  if (isNum(l.tintAmount)) out.tintAmount = l.tintAmount;
  if (isNum(l.depth)) out.depth = Math.min(1, Math.max(0, l.depth));
  if (kitbash) out.kitbash = kitbash;
  if (reef) out.reef = reef;
  if (field) out.field = field;
  if (l.anchor === 'top' || l.anchor === 'bottom') out.anchor = l.anchor;
  if (Array.isArray(l.variants)) {
    const variants = l.variants.filter(isStr);
    if (variants.length) out.variants = variants;
  }
  // glow points are fractions of the base tile; on a variant cycle they
  // would land at the wrong spots on the other art, so the two never mix
  const glow = cleanGlow(l.glow);
  if (glow && !out.variants) out.glow = glow;
  if (l.twinkle === true) out.twinkle = true;
  return out;
}

function cleanSprite(v: unknown): SceneSprite | null {
  if (!v || typeof v !== 'object') return null;
  const sp = v as SceneSprite;
  if (!isStr(sp.image) || !isNum(sp.width) || sp.width <= 0 || !isNum(sp.speed)) return null;
  if (!isNum(sp.count) || sp.count < 1) return null;
  if (!isNum(sp.y) && sp.y !== 'ground') return null;
  const timed =
    isNum(sp.spawnEveryMin) && isNum(sp.spawnEveryMax) && sp.spawnEveryMax >= sp.spawnEveryMin;
  // a rare visitor that cannot move would spawn once and sit on stage
  // forever, never exiting and never visiting again: drop it
  if (timed && sp.speed === 0) return null;
  const out: SceneSprite = {
    image: sp.image,
    width: sp.width,
    y: sp.y,
    speed: sp.speed,
    // a visitor is one of a kind; a plain sprite's instances are capped
    count: timed ? 1 : Math.min(Math.floor(sp.count), MAX_SPRITE_COUNT),
  };
  if (isNum(sp.groundOffset)) out.groundOffset = sp.groundOffset;
  if (isNum(sp.bob)) out.bob = sp.bob;
  if (isNum(sp.bobSpeed)) out.bobSpeed = sp.bobSpeed;
  if (isNum(sp.opacity)) out.opacity = sp.opacity;
  if (sp.flip === true) out.flip = true;
  if (isNum(sp.x)) out.x = sp.x;
  if (isNum(sp.variance)) out.variance = sp.variance;
  if (sp.ring === true) out.ring = true;
  if (isHex(sp.tint)) out.tint = sp.tint;
  if (isNum(sp.tintAmount)) out.tintAmount = sp.tintAmount;
  if (isNum(sp.minGap)) out.minGap = sp.minGap;
  if (isNum(sp.layer)) out.layer = Math.floor(sp.layer);
  if (timed) {
    out.spawnEveryMin = sp.spawnEveryMin;
    out.spawnEveryMax = sp.spawnEveryMax;
  }
  if (Array.isArray(sp.images)) {
    const images = sp.images.filter(isStr).slice(0, MAX_SPRITE_ART);
    if (images.length) out.images = images;
  }
  if (isStr(sp.underside)) out.underside = sp.underside;
  if (Array.isArray(sp.undersides)) {
    const undersides = sp.undersides.filter(isStr).slice(0, MAX_SPRITE_ART);
    if (undersides.length) out.undersides = undersides;
  }
  if (isNum(sp.undersideOverlap))
    out.undersideOverlap = Math.min(0.9, Math.max(0, sp.undersideOverlap));
  if (Array.isArray(sp.tints)) {
    // a palette entry the hex helpers can't parse would NaN the tint
    // bake, so the palette keeps only strict hex, like every tint
    const tints = sp.tints.filter(isHex).slice(0, MAX_SPRITE_ART);
    if (tints.length) out.tints = tints;
  }
  if (isNum(sp.yJitter)) out.yJitter = sp.yJitter;
  if (isNum(sp.jitter)) out.jitter = Math.min(1, Math.max(0, sp.jitter));
  if (isNum(sp.depth)) out.depth = Math.min(1, Math.max(0, sp.depth));
  if (isNum(sp.swim)) out.swim = sp.swim;
  if (sp.pulse === true) out.pulse = true;
  if (isNum(sp.wobble)) out.wobble = sp.wobble;
  if (isNum(sp.flap)) out.flap = sp.flap;
  if (isNum(sp.spin)) out.spin = sp.spin;
  if (sp.fade === true) out.fade = true;
  if (sp.blink === true) out.blink = true;
  if (isNum(sp.hover) && sp.hover > 0) out.hover = sp.hover;
  if (isNum(sp.flutter)) out.flutter = sp.flutter;
  if (isNum(sp.schoolOf) && sp.schoolOf > 1) {
    out.schoolOf = Math.min(Math.floor(sp.schoolOf), MAX_SPRITE_COUNT);
  }
  if (sp.behavior === 'dart' || sp.behavior === 'school') out.behavior = sp.behavior;
  if (isNum(sp.dartRange)) out.dartRange = sp.dartRange;
  if (isStr(sp.holiday)) out.holiday = sp.holiday;
  return out;
}

function cleanStarLayer(v: unknown): StarLayer | null {
  if (!v || typeof v !== 'object') return null;
  const st = v as StarLayer;
  if (!isNum(st.count) || st.count < 0 || !isNum(st.speed) || !isNum(st.size)) return null;
  const out: StarLayer = {
    count: Math.min(Math.floor(st.count), MAX_STAR_COUNT),
    speed: st.speed,
    size: st.size,
  };
  if (typeof st.twinkle === 'boolean') out.twinkle = st.twinkle;
  return out;
}

const WAVES: readonly string[] = ['sine', 'triangle', 'sawtooth', 'square'];

function cleanAudio(v: unknown): SceneAudio | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const a = v as SceneAudio;
  if (!WAVES.includes(a.wave) || !isNum(a.volume) || !Array.isArray(a.chords)) return undefined;
  const chords = a.chords.filter(
    (c): c is number[] => Array.isArray(c) && c.length > 0 && c.every(isNum),
  );
  if (!chords.length) return undefined;
  return { wave: a.wave, volume: a.volume, chords };
}

/** a sky survives only with both stops as strict hex; a junk stop drops the palette, not the scene */
function cleanSky(v: unknown): SceneSky | undefined {
  if (!v || typeof v !== 'object') return undefined;
  const s = v as SceneSky;
  if (!isHex(s.from) || !isHex(s.to)) return undefined;
  return { from: s.from, to: s.to };
}

function cleanScene(v: unknown): SceneDef | null {
  if (!v || typeof v !== 'object') return null;
  const sc = v as SceneDef;
  if (!isStr(sc.id) || !isStr(sc.name) || !isStr(sc.background)) return null;
  if (!Array.isArray(sc.layers) || !Array.isArray(sc.sprites)) return null;
  const layers = sc.layers.map(cleanLayer).filter((l): l is SceneLayer => l !== null);
  if (!layers.length) return null;
  const sprites = sc.sprites
    .map(cleanSprite)
    .filter((sp): sp is SceneSprite => sp !== null)
    .map((sp) =>
      // a sprite pinned to a layer this scene doesn't have would draw
      // in the overflow pass over everything, or never draw at all
      sp.layer === undefined
        ? sp
        : { ...sp, layer: Math.min(Math.max(sp.layer, 0), layers.length - 1) },
    );
  const out: SceneDef = {
    id: sc.id,
    name: sc.name,
    // a backdrop that isn't a hex color falls back to black rather
    // than dropping a scene that is otherwise fine
    background: isBackdrop(sc.background) ? sc.background : '#000000',
    layers,
    sprites,
  };
  const sky = cleanSky(sc.sky);
  if (sky) out.sky = sky;
  const skyDawn = cleanSky(sc.skyDawn);
  if (skyDawn) out.skyDawn = skyDawn;
  const skyDusk = cleanSky(sc.skyDusk);
  if (skyDusk) out.skyDusk = skyDusk;
  if (isNum(sc.moon?.x) && isNum(sc.moon?.y) && isNum(sc.moon?.r))
    out.moon = { x: sc.moon.x, y: sc.moon.y, r: sc.moon.r };
  if (Array.isArray(sc.stars)) {
    const stars = sc.stars.map(cleanStarLayer).filter((st): st is StarLayer => st !== null);
    if (stars.length) out.stars = stars;
  }
  if (sc.rays === true) out.rays = true;
  if (Array.isArray(sc.fog)) {
    const fog = sc.fog.map(cleanFog).filter((f): f is SceneFog => f !== null);
    if (fog.length) out.fog = fog;
  }
  if (isHex(sc.haze)) out.haze = sc.haze;
  if (isNum(sc.hazeAmount)) out.hazeAmount = Math.min(1, Math.max(0, sc.hazeAmount));
  const street = cleanStreet(sc.street);
  if (street) out.street = street;
  if (sc.searchlights === true) out.searchlights = true;
  if (sc.bubbles === true) out.bubbles = true;
  if (sc.caustics === true) out.caustics = true;
  if (sc.shootingStars === true) out.shootingStars = true;
  if (sc.shimmer === true) out.shimmer = true;
  if (sc.motes === true) out.motes = true;
  if (sc.starBand === true) out.starBand = true;
  const audio = cleanAudio(sc.audio);
  if (audio) out.audio = audio;
  if (sc.clock === true) out.clock = true;
  return out;
}

/** keep only the scenes that parse; a bad manifest never blanks the saver */
export function parseManifest(data: unknown): SceneDef[] {
  if (!data || typeof data !== 'object') return [];
  const scenes = (data as ScreensaverManifest).scenes;
  if (!Array.isArray(scenes)) return [];
  return scenes.map(cleanScene).filter((sc): sc is SceneDef => sc !== null);
}

/** the served manifest when it loads, the builtin scenes when it doesn't */
export async function loadScenes(): Promise<SceneDef[]> {
  try {
    const res = await fetch(assetURL('manifest.json'));
    if (!res.ok) return BUILTIN_SCENES;
    const scenes = parseManifest(await res.json());
    return scenes.length ? scenes : BUILTIN_SCENES;
  } catch {
    return BUILTIN_SCENES;
  }
}

/** every image file a scene needs, in first-use order */
export function sceneImages(scene: SceneDef): string[] {
  const files = new Set<string>();
  for (const p of scene.street?.props ?? []) files.add(p.file);
  for (const l of scene.layers) {
    if (l.image) files.add(l.image);
    for (const v of l.variants ?? []) files.add(v);
    if (l.kitbash) {
      for (const f of [...l.kitbash.bases, ...l.kitbash.mids, ...l.kitbash.roofs]) files.add(f);
      for (const d of l.kitbash.districts ?? []) {
        for (const f of [...(d.bases ?? []), ...(d.mids ?? []), ...(d.roofs ?? [])]) files.add(f);
        if (d.strip) files.add(d.strip);
        if (d.gap?.art) files.add(d.gap.art);
        if (d.gap?.artAlt) files.add(d.gap.artAlt);
        if (d.gap?.backArt) files.add(d.gap.backArt);
      }
    }
    if (l.reef) {
      for (const f of l.reef.parts) files.add(f);
      for (const f of l.reef.scatter ?? []) files.add(f);
      for (const d of l.reef.zones ?? []) {
        for (const f of d.parts ?? []) files.add(f);
        if (d.strip) files.add(d.strip);
        if (d.gap?.art) files.add(d.gap.art);
        if (d.gap?.artAlt) files.add(d.gap.artAlt);
        if (d.gap?.backArt) files.add(d.gap.backArt);
      }
    }
    if (l.field) {
      for (const f of l.field.parts) files.add(f);
      for (const d of l.field.regions ?? []) {
        for (const f of d.parts ?? []) files.add(f);
        if (d.gap?.art) files.add(d.gap.art);
        if (d.gap?.artAlt) files.add(d.gap.artAlt);
        if (d.gap?.backArt) files.add(d.gap.backArt);
      }
    }
  }
  for (const sp of scene.sprites) {
    files.add(sp.image);
    for (const v of sp.images ?? []) files.add(v);
    if (sp.underside) files.add(sp.underside);
    for (const v of sp.undersides ?? []) files.add(v);
  }
  return [...files];
}

export function loadImage(file: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`screensaver art failed to load: ${file}`));
    img.src = assetURL(file);
  });
}

// Keep the generic manifest available for clients without the route renderer.
export function playbackScene(sc: SceneDef): SceneDef {
  // The route now owns the large encounters. Leave ambient swimmers and
  // small debris to the original depth layers and keep holiday visitors.
  if (sc.id === 'sea') {
    const replaced = new Set([
      'sub-1.png',
      'diver-1.png',
      'tang-blue.png',
      'turtle-b.png',
      'jelly-b-bell.png',
    ]);
    return {
      ...sc,
      sprites: sc.sprites
        .filter((sp) => !replaced.has(sp.image))
        .map((sp) => {
          if (sp.holiday || sp.layer !== 2) return sp;
          if (sp.pulse) return { ...sp, count: 1 };
          return { ...sp, layer: 1 };
        }),
    };
  }
  if (sc.id === 'voyage') {
    return {
      ...sc,
      layers: [],
      sprites: [],
      stars: [],
      fog: [],
      motes: false,
      starBand: false,
    };
  }
  if (sc.id !== 'city') return sc;
  return {
    ...sc,
    layers: [],
    searchlights: false,
    moon: undefined,
    street: sc.street && {
      ...sc.street,
      speed: plan.speed,
      height: 106,
      lampEvery: 360,
    },
    // The journey's decorated tree is rooted in the square. The old mid-plane
    // sprite has no layer here and otherwise slides through moving traffic.
    sprites: sc.sprites.filter((sp) => sp.holiday && sp.image !== 'lm-tree.png'),
  };
}
const winterArt = ['northline.png', 'snowbank.png', 'snowline.png'];
const fairArt = ['festival-streets.png', 'festive-gates.png', 'markets.png'];
const guests = ['parade.png', 'revelers.png', 'trimmings.png'];
export const holidayStreets = [...winterArt, ...fairArt, ...guests];
type Season = import('./holidays').HolidayId | null;
export function seasonalArt(h: Season) {
  return h ? [...guests, ...(h === 'christmas' ? winterArt : fairArt)] : [];
}
export function playbackImages(sc: SceneDef, h: Season = null) {
  const selected = seasonalArt(h);
  if (sc.id === 'voyage') return [...plan.voyage];
  return sc.id === 'city'
    ? [
        ...paintings(h),
        ...plan.art.filter((f) => selected.includes(f) || !holidayStreets.includes(f)),
        ...sceneImages(sc),
      ]
    : [...sceneImages(sc), ...(sc.id === 'sea' ? plan.sea : [])];
}
