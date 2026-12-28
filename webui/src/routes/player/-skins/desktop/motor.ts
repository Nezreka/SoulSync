/**
 * the one clock everything that moves on the old desktop goes by: the
 * monitor, the lamps, the notes. thirty pictures a second, as these always
 * had, and none at all once the music has stopped and they've come to rest.
 */

import { VIZ_BANDS } from '@/lib/visualizer';

import { Clock, type Levels } from '../scene';
import { OldSound } from './sound';

const WAVE = 128;
/** a bit less than a thirtieth of a second, or every third picture is dropped */
const EVERY = 31;
/** paused, it goes on this long: bars have to fall */
const SETTLES = 1.2;

export interface Hears {
  analyser(): AnalyserNode | null;
  levels(): Levels | null;
}

export class Motor {
  readonly clock = new Clock();
  readonly sound = new OldSound(VIZ_BANDS, WAVE);
  playing = false;
  /** less motion was asked for: one picture, then nothing */
  still = false;
  /** how loud the song is here by its own analysis, for sound that can't be listened in on */
  quiet = 0.5;
  private readonly painters = new Set<(dt: number) => void>();
  private readonly raw = new Float32Array(2048);
  private frame = 0;
  private last = 0;
  private rest = 0;

  /** ``every``: the least milliseconds between two pictures. 0 is all the screen can show */
  constructor(
    private readonly engine: Hears,
    private readonly every = EVERY,
  ) {}

  /** ``paint`` for every picture, until what it gives back is called */
  add(paint: (dt: number) => void): () => void {
    this.painters.add(paint);
    this.wake();
    return () => {
      this.painters.delete(paint);
      if (this.painters.size) return;
      cancelAnimationFrame(this.frame);
      this.frame = 0;
    };
  }

  wake() {
    this.rest = 0;
    if (this.painters.size) this.frame ||= requestAnimationFrame(this.tick);
  }

  private readonly tick = (at: number) => {
    this.frame = 0;
    if (!this.still && this.last && at - this.last < this.every) {
      this.frame = requestAnimationFrame(this.tick);
      return;
    }
    const dt = this.last ? Math.min(0.1, Math.max(0.001, (at - this.last) / 1000)) : 0.033;
    this.last = at;
    if (!this.still) this.hear(dt);
    for (const paint of this.painters) paint(this.still ? 0 : dt);
    if (this.playing) this.rest = 0;
    else this.rest += dt;
    if (this.still || (this.rest > SETTLES && this.clock.atRest)) this.last = 0;
    else if (this.painters.size) this.frame = requestAnimationFrame(this.tick);
  };

  private hear(dt: number) {
    const { clock, sound, playing } = this;
    const node = playing ? this.engine.analyser() : null;
    const levels = playing ? this.engine.levels() : null;
    clock.step(playing, dt, levels, this.quiet);
    clock.listen(node);
    sound.bands.set(clock.bands);
    this.waveOf(node, levels?.volume ?? 1);
    sound.step(playing || clock.pace > 0.02, dt);
  }

  private waveOf(node: AnalyserNode | null, volume: number) {
    const { wave } = this.sound;
    if (!node) {
      // it plays somewhere else: something like it, as loud as the song is here
      const t = this.clock.turned;
      const loud = this.quiet * this.clock.pace * 0.7;
      for (let i = 0; i < WAVE; i++)
        wave[i] = loud * (Math.sin(i * 0.21 + t * 9) * 0.7 + Math.sin(i * 0.47 - t * 5) * 0.3);
      return;
    }
    node.getFloatTimeDomainData(this.raw);
    const n = Math.min(node.fftSize, this.raw.length);
    // what's on the record, not how far you turned it up
    const k = 1 / Math.max(0.05, volume);
    for (let i = 0; i < WAVE; i++)
      wave[i] = Math.min(1, Math.max(-1, this.raw[Math.floor((i * n) / WAVE)] * k));
  }
}
