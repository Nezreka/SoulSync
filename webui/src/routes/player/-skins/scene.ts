/** what a stage gets to draw with, and the clock it turns by */

import { logBandRanges, mapLogBands, VIZ_BANDS, VIZ_FMAX, VIZ_FMIN } from '@/lib/visualizer';

import type { Look } from './look';
import type { Pen } from './pen';

import { clamp, vu, VuNeedle } from './decks';

export interface Scene {
  look: Look;
  title: string;
  artist: string;
  /** the cover, once it's here */
  art: HTMLImageElement | null;
  playing: boolean;
  /** 0 to 1: where the song is, or where a hand holds it */
  at: number;
  /** the arm is in its rest, or held beside the record */
  off: boolean;
  /** a hand is on it */
  held: boolean;
  /** seconds */
  duration: number;
  /** how loud the song is along its length, 0 to 1. empty: not known */
  wave: readonly number[];
  /** false for the small pictures in the skin list: nothing moves */
  live: boolean;
  /** where the pointer is on the page, -1 to 1 each way: a disc shines by it */
  lean: { x: number; y: number };
}

/** left and right as they're heard now, from the browser. null: no way to know */
export interface Levels {
  left: AnalyserNode;
  right: AnalyserNode;
  /** the element's own volume: a needle reads the record, not how far you turned it up */
  volume: number;
}

/**
 * the time a stage turns by. it runs up when the music starts and down when
 * it stops, like a real motor, then stands still and costs nothing.
 */
export class Clock {
  /** seconds of turning so far */
  turned = 0;
  /** 0 stands, 1 runs */
  pace = 0;
  /** seconds since the last picture */
  dt = 0;
  readonly left = new VuNeedle();
  readonly right = new VuNeedle();
  /** what's heard, bass first, 0 to 1 */
  readonly bands = new Float32Array(VIZ_BANDS);
  private readonly wave = new Float32Array(2048);
  private readonly bins = new Uint8Array(1024);
  private readonly mapped = new Uint8Array(VIZ_BANDS);
  private ranges: { rate: number; list: ReturnType<typeof logBandRanges> } | null = null;

  /** ``quiet``: how loud the song is here by its own analysis, for sound we can't listen in on */
  step(playing: boolean, dt: number, levels: Levels | null, quiet: number) {
    this.dt = dt;
    const to = playing ? 1 : 0;
    this.pace += (to - this.pace) * Math.min(1, dt * (playing ? 3.2 : 2.4));
    if (Math.abs(to - this.pace) < 0.004) this.pace = to;
    this.turned += dt * this.pace;
    const [l, r] = playing ? this.loudness(levels, quiet) : [0, 0];
    this.left.step(vu.place(l), dt);
    this.right.step(vu.place(r), dt);
  }

  private loudness(levels: Levels | null, quiet: number): [number, number] {
    if (!levels) {
      // no sound to read here (it plays on another device): the song's own shape moves them
      const sway = 0.86 + 0.14 * Math.sin(this.turned * 7.3) * Math.sin(this.turned * 2.9);
      return [quiet * 0.24 * sway, quiet * 0.24 * (1.72 - sway)];
    }
    const k = 1 / Math.max(0.05, levels.volume);
    return [this.rms(levels.left) * k, this.rms(levels.right) * k];
  }

  private rms(node: AnalyserNode): number {
    const n = Math.min(node.fftSize, this.wave.length);
    node.getFloatTimeDomainData(this.wave);
    let sum = 0;
    for (let i = 0; i < n; i++) sum += this.wave[i] * this.wave[i];
    return Math.sqrt(sum / n);
  }

  /** the spectrum, for a stage that shows it */
  listen(node: AnalyserNode | null) {
    if (!node) {
      for (let i = 0; i < this.bands.length; i++) {
        const v = 0.3 + 0.22 * Math.sin(this.turned * 2.1 + i * 0.55) * Math.sin(this.turned + i);
        this.bands[i] += (v * this.pace - this.bands[i]) * 0.2;
      }
      return;
    }
    const rate = node.context.sampleRate;
    if (this.ranges?.rate !== rate)
      this.ranges = {
        rate,
        list: logBandRanges(rate, node.fftSize, VIZ_BANDS, VIZ_FMIN, VIZ_FMAX),
      };
    node.getByteFrequencyData(this.bins);
    mapLogBands(this.bins, this.ranges.list, this.mapped);
    for (let i = 0; i < this.bands.length; i++) this.bands[i] = this.mapped[i] / 255;
  }

  get atRest(): boolean {
    return this.pace === 0 && this.left.at < 0.002 && this.right.at < 0.002;
  }
}

/**
 * what a stage remembers between two pictures: drawings that don't change
 * (a record's grooves, a printed scale) and how far its reels have turned.
 */
export class Keep {
  /** device pixels to one of ours */
  scale = 1;
  private readonly layers = new Map<string, { key: string; canvas: HTMLCanvasElement }>();
  readonly numbers: Record<string, number> = {};
  readonly things: Record<string, unknown> = {};

  /** ``draw`` once, and again only when ``key`` or the size changes */
  layer(g: Pen, name: string, key: string, w: number, h: number, draw: (g: Pen) => void) {
    if (w < 1 || h < 1) return;
    const full = `${key}|${w}x${h}@${this.scale}`;
    let have = this.layers.get(name);
    if (have?.key !== full) {
      const canvas = have?.canvas ?? document.createElement('canvas');
      canvas.width = Math.ceil(w * this.scale);
      canvas.height = Math.ceil(h * this.scale);
      const own = canvas.getContext('2d');
      if (!own) return;
      own.setTransform(this.scale, 0, 0, this.scale, 0, 0);
      draw(own);
      have = { key: full, canvas };
      this.layers.set(name, have);
    }
    g.drawImage(have.canvas, 0, 0, have.canvas.width / this.scale, have.canvas.height / this.scale);
  }

  /** how far something has turned. its speed changes as a reel fills, so it's added up */
  turn(name: string, perSecond: number, clock: Clock, start = 0): number {
    const at = (this.numbers[name] ?? start) + perSecond * clock.pace * clock.dt;
    this.numbers[name] = at;
    return at;
  }

  /** ``to``, a bit nearer each picture. ``fast``: how much of the way in a second */
  ease(name: string, to: number, clock: Clock, fast: number, still: boolean): number {
    const from = this.numbers[name];
    const at =
      from === undefined || still ? to : from + (to - from) * clamp(1 - Math.exp(-fast * clock.dt));
    this.numbers[name] = Math.abs(to - at) < 0.0004 ? to : at;
    return this.numbers[name];
  }
}

/** what a pointer holds */
export interface Handle {
  /** arm: lifts, and the music with it. wind: turns it. dial and ring: points at a place */
  kind: 'arm' | 'wind' | 'dial' | 'ring';
  /** the place it's at with the pointer here. null: beside the record */
  move(x: number, y: number): number | null;
}

export interface Stage {
  /** draws one picture. true: something is still on its way, draw another */
  paint(g: Pen, w: number, h: number, scene: Scene, clock: Clock, keep: Keep): boolean | void;
  /** what's under a pointer that can be held */
  grab?(
    x: number,
    y: number,
    w: number,
    h: number,
    scene: Scene,
    keep: Keep,
    at: number,
  ): Handle | null;
  /** a click beside that plays and pauses */
  deck?: boolean;
  /** it moves with the pointer passing over, held or not */
  brush?(dx: number, dy: number, w: number, keep: Keep): void;
  /** it shows the spectrum */
  hears?: boolean;
  /** it moves even when nothing plays */
  alive?: boolean;
}
