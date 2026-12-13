/**
 * what a screensaver scene is. a scene is data, not code: layers that
 * scroll at their own speeds over one shared ground line, sprites that
 * drift or drive through, and the mood around them (sky, stars, moon,
 * rays, a pad of chords). the scenes ship as static files
 * (webui/static/screensaver/manifest.json + the art beside it) so the
 * same manifest can feed a renderer on the apps or the roku later; the
 * builtin copy below is the fallback when the fetch fails.
 */

import { appURL } from '@/platform/url-base';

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

export interface SceneLayer {
  image: string;
  /** scroll speed in scene units per second; 0 is still */
  speed: number;
  /** drawn height in scene units; the width follows the art's aspect */
  height: number;
  opacity?: number;
  /** atmospheric depth: the art is mixed toward this color */
  tint?: string;
  tintAmount?: number;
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
    moon: { x: 0.79, y: 0.19, r: 62 },
    stars: [
      { count: 90, speed: 0.6, size: 2.4, twinkle: true },
      { count: 50, speed: 1.4, size: 3.2, twinkle: true },
    ],
    clock: true,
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
      },
      {
        image: 'city-far.png',
        speed: 3,
        height: 330,
        opacity: 0.55,
        tint: '#6d54c9',
        tintAmount: 0.45,
        anchor: 'bottom',
      },
      {
        image: 'city-mid2.png',
        speed: 5.5,
        height: 400,
        opacity: 0.7,
        tint: '#51348f',
        tintAmount: 0.35,
        anchor: 'bottom',
      },
      {
        image: 'city-mid.png',
        speed: 8,
        height: 500,
        opacity: 0.85,
        tint: '#3a2470',
        tintAmount: 0.25,
        anchor: 'bottom',
      },
      {
        image: 'city-near.png',
        speed: 18,
        height: 300,
        opacity: 1,
        anchor: 'bottom',
        glow: {
          points: [
            0.3185, 0.3637, 0.4092, 0.4552, 0.5016, 0.5477, 0.5937, 0.6401, 0.6863, 0.7322, 0.7767,
            0.8231,
          ],
          y: 0.95,
          radius: 120,
          color: '#ffdf9e',
          alpha: 0.13,
        },
      },
      {
        image: 'city-front.png',
        speed: 26,
        height: 54,
        opacity: 0.96,
        tint: '#0a0618',
        tintAmount: 0.55,
        anchor: 'bottom',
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
      },
      {
        image: 'city-bridge.png',
        width: 1600,
        y: 'ground',
        groundOffset: 0,
        speed: 5,
        count: 1,
        layer: 2,
        spawnEveryMin: 190,
        spawnEveryMax: 330,
      },
      {
        image: 'city-tower.png',
        width: 132,
        y: 'ground',
        groundOffset: 0,
        speed: 8,
        count: 1,
        layer: 4,
        spawnEveryMin: 130,
        spawnEveryMax: 230,
      },
      {
        image: 'car.png',
        images: ['car-wagon.png', 'car-pickup.png'],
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
        layer: 5,
      },
      {
        image: 'car.png',
        images: ['car-wagon.png', 'car-pickup.png'],
        tints: ['#b84a6e', '#3f7fbf', '#3fae7a', '#c9a227', '#7a4fd0', '#d0603a'],
        tintAmount: 0.45,
        width: 118,
        y: 'ground',
        groundOffset: 2,
        speed: 175,
        count: 3,
        flip: true,
        minGap: 50,
        layer: 5,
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
    ],
  },
  {
    id: 'sea',
    name: 'Deep Sea',
    background: '#062a3f',
    sky: { from: '#0a4a66', to: '#041c2c' },
    rays: true,
    bubbles: true,
    caustics: true,
    shimmer: true,
    motes: true,
    clock: true,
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
        image: 'sea-murk.png',
        speed: 1,
        height: 560,
        opacity: 0.32,
        tint: '#041e30',
        tintAmount: 0.5,
        anchor: 'bottom',
      },
      {
        image: 'sea-far.png',
        speed: 2,
        height: 430,
        opacity: 0.38,
        tint: '#0a4a66',
        tintAmount: 0.55,
        anchor: 'bottom',
      },
      {
        image: 'sea-mid.png',
        speed: 5,
        height: 545,
        opacity: 0.68,
        tint: '#06334d',
        tintAmount: 0.35,
        anchor: 'bottom',
      },
      {
        image: 'sea-near.png',
        speed: 11,
        height: 770,
        opacity: 1,
        anchor: 'bottom',
        variants: ['sea-near-b.png'],
        tint: '#0a3d57',
        tintAmount: 0.35,
      },
      {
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
      {
        image: 'fish-school.png',
        width: 380,
        y: 0.34,
        speed: -26,
        count: 1,
        bob: 10,
        bobSpeed: 0.4,
        opacity: 0.75,
        flip: true,
        tint: '#0a4a66',
        tintAmount: 0.45,
        yJitter: 0.02,
      },
      {
        image: 'fish-1.png',
        width: 120,
        y: 0.42,
        speed: 34,
        count: 2,
        bob: 8,
        bobSpeed: 0.6,
        flip: true,
        swim: 6,
        variance: 0.5,
        yJitter: 0.03,
      },
      {
        image: 'fish-3.png',
        width: 95,
        y: 0.52,
        speed: -42,
        count: 2,
        bob: 9,
        bobSpeed: 0.5,
        flip: true,
        swim: 6,
        variance: 0.5,
        yJitter: 0.03,
      },
      {
        image: 'fish-5.png',
        width: 150,
        y: 0.6,
        speed: 52,
        count: 2,
        bob: 7,
        bobSpeed: 0.7,
        flip: true,
        swim: 5,
        variance: 0.5,
        yJitter: 0.025,
      },
      {
        image: 'fish-2.png',
        width: 70,
        y: 0.3,
        speed: 22,
        count: 3,
        bob: 6,
        bobSpeed: 0.8,
        opacity: 0.7,
        flip: true,
        tint: '#0a4a66',
        tintAmount: 0.3,
        swim: 5,
        variance: 0.5,
        yJitter: 0.03,
      },
      {
        image: 'fish-7.png',
        width: 180,
        y: 0.68,
        speed: -60,
        count: 1,
        bob: 8,
        bobSpeed: 0.45,
        flip: true,
        swim: 6,
        variance: 0.5,
        yJitter: 0.02,
      },
      {
        image: 'fish-long.png',
        width: 175,
        y: 0.47,
        speed: -48,
        count: 2,
        bob: 6,
        bobSpeed: 0.5,
        flip: true,
        tint: '#0a4a66',
        tintAmount: 0.3,
        swim: 8,
        variance: 0.5,
        yJitter: 0.03,
      },
      {
        image: 'fish-disc.png',
        width: 92,
        y: 0.57,
        speed: 30,
        count: 2,
        bob: 7,
        bobSpeed: 0.55,
        flip: true,
        swim: 3,
        variance: 0.5,
        yJitter: 0.03,
      },
      {
        image: 'jellyfish-bell.png',
        underside: 'jellyfish-tentacles.png',
        undersideOverlap: 0.126,
        width: 120,
        y: 0.38,
        speed: 7,
        count: 2,
        opacity: 0.85,
        variance: 1,
        pulse: true,
      },
      {
        image: 'jellyfish-2-bell.png',
        underside: 'jellyfish-2-tentacles.png',
        undersideOverlap: 0.177,
        width: 104,
        y: 0.45,
        speed: 6,
        count: 2,
        opacity: 0.85,
        variance: 1,
        pulse: true,
      },
      {
        image: 'jellyfish-hat-bell.png',
        underside: 'jellyfish-hat-tentacles.png',
        undersideOverlap: 0.143,
        width: 118,
        y: 0.4,
        speed: 7,
        count: 1,
        opacity: 0.9,
        variance: 1,
        pulse: true,
        holiday: 'christmas',
      },
      {
        image: 'sea-turtle.png',
        width: 250,
        y: 0.4,
        speed: 13,
        count: 1,
        bob: 6,
        bobSpeed: 0.3,
        opacity: 0.92,
        layer: 2,
        wobble: 0.07,
        spawnEveryMin: 170,
        spawnEveryMax: 290,
      },
      {
        image: 'anemone.png',
        width: 150,
        y: 'ground',
        groundOffset: 4,
        speed: 0,
        count: 1,
        x: 0.3,
      },
      {
        image: 'clownfish.png',
        width: 66,
        y: 0.845,
        speed: 0,
        count: 1,
        x: 0.315,
        swim: 4,
        behavior: 'dart',
        dartRange: 95,
      },
      {
        image: 'clownfish.png',
        width: 52,
        y: 0.865,
        speed: 0,
        count: 1,
        x: 0.282,
        swim: 4,
        behavior: 'dart',
        dartRange: 70,
      },
      {
        image: 'bluetang.png',
        width: 110,
        y: 0.44,
        speed: 40,
        count: 1,
        bob: 6,
        bobSpeed: 0.5,
        flip: true,
        swim: 5,
        behavior: 'school',
      },
      {
        image: 'seahorse.png',
        width: 46,
        y: 0.8,
        speed: 0,
        count: 3,
        bob: 9,
        bobSpeed: 0.35,
        opacity: 0.9,
        variance: 1,
        wobble: 0.14,
      },
      {
        image: 'manta.png',
        width: 300,
        y: 0.3,
        speed: 24,
        flip: true,
        count: 1,
        opacity: 0.8,
        layer: 2,
        flap: 1,
        spawnEveryMin: 240,
        spawnEveryMax: 420,
      },
      {
        image: 'submarine.png',
        width: 300,
        y: 0.5,
        speed: 30,
        flip: true,
        count: 1,
        bob: 6,
        bobSpeed: 0.3,
        opacity: 0.95,
        layer: 2,
        spawnEveryMin: 300,
        spawnEveryMax: 480,
      },
      {
        image: 'shark.png',
        width: 560,
        y: 0.52,
        speed: 20,
        flip: true,
        count: 1,
        opacity: 0.5,
        layer: 0,
        tint: '#041c2c',
        tintAmount: 0.45,
        swim: 6,
        fade: true,
        spawnEveryMin: 480,
        spawnEveryMax: 780,
      },
      {
        image: 'whale.png',
        width: 680,
        y: 0.42,
        speed: 9,
        flip: true,
        count: 1,
        opacity: 0.34,
        layer: 0,
        tint: '#041c2c',
        tintAmount: 0.5,
        fade: true,
        spawnEveryMin: 600,
        spawnEveryMax: 960,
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
    layers: [{ image: 'nebula.jpg', speed: 1.5, height: 1080, opacity: 0.9, anchor: 'top' }],
    sprites: [
      {
        image: 'planet.png',
        width: 330,
        y: 0.3,
        speed: 1.6,
        count: 1,
        bob: 5,
        bobSpeed: 0.15,
        x: 0.74,
        ring: true,
      },
      {
        image: 'moonlet.png',
        width: 74,
        y: 0.16,
        speed: 2.2,
        count: 1,
        bob: 4,
        bobSpeed: 0.2,
        x: 0.3,
      },
      {
        image: 'ufo.png',
        width: 130,
        y: 0.2,
        speed: 26,
        count: 1,
        bob: 5,
        bobSpeed: 0.4,
        tint: '#7fd4ff',
        tintAmount: 0.22,
        hover: 3,
        spawnEveryMin: 300,
        spawnEveryMax: 520,
      },
      {
        image: 'astronaut.png',
        width: 110,
        y: 0.55,
        speed: 7,
        count: 1,
        bob: 8,
        bobSpeed: 0.25,
        spin: 0.22,
        spawnEveryMin: 260,
        spawnEveryMax: 460,
      },
      {
        image: 'satellite.png',
        width: 170,
        y: 0.12,
        speed: 34,
        count: 1,
        blink: true,
        spawnEveryMin: 200,
        spawnEveryMax: 380,
      },
      {
        // foreground asteroids: big dark rocks that drift across the
        // front of the frame now and then, fading in and out at the
        // edges so they never pop. no layer pin: they ride the front
        // pass, listed last so they cross in front of the planet
        image: 'asteroid.png',
        images: ['asteroid-2.png'],
        width: 210,
        y: 0.68,
        speed: 13,
        count: 1,
        fade: true,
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
  return { after: Math.floor(f.after), color: f.color, alpha: f.alpha, from: f.from, to: f.to };
}

function cleanLayer(v: unknown): SceneLayer | null {
  if (!v || typeof v !== 'object') return null;
  const l = v as SceneLayer;
  if (!isStr(l.image) || !isNum(l.speed) || !isNum(l.height) || l.height <= 0) return null;
  const out: SceneLayer = { image: l.image, speed: l.speed, height: l.height };
  if (isNum(l.opacity)) out.opacity = l.opacity;
  if (isHex(l.tint)) out.tint = l.tint;
  if (isNum(l.tintAmount)) out.tintAmount = l.tintAmount;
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
  if (isNum(sp.swim)) out.swim = sp.swim;
  if (sp.pulse === true) out.pulse = true;
  if (isNum(sp.wobble)) out.wobble = sp.wobble;
  if (isNum(sp.flap)) out.flap = sp.flap;
  if (isNum(sp.spin)) out.spin = sp.spin;
  if (sp.fade === true) out.fade = true;
  if (sp.blink === true) out.blink = true;
  if (isNum(sp.hover) && sp.hover > 0) out.hover = sp.hover;
  if (isNum(sp.flutter)) out.flutter = sp.flutter;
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
  for (const l of scene.layers) {
    files.add(l.image);
    for (const v of l.variants ?? []) files.add(v);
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
