// milkdrop as one more visual of the theater. it paints like the others
// (lib/visualizer/painters.ts, and the dock's in media-player-v2.js), so the
// crossfade, the dimming, the quality and the auto change work on it too.
// this file is small and always there; the engine and its presets are
// fetched the first time it's picked, and the graphics memory is given back
// when it hasn't been drawn for a while.

import type { VizFrame } from '../visualizer/frame';
import type { MilkdropEngine } from './engine';

import { readPrefs, writePrefs, type Every, type Prefs } from './prefs';
import { Program } from './program';

const SAMPLES = 1024;
const BLEND_S = 2.7;
/** a change that is due waits this long for a beat to land on */
const WAIT_FOR_BEAT_S = 3;
const FADE_IN_S = 1.2;
const LET_GO_MS = 20_000;
/** presets in a row that broke before it gives up */
const GIVE_UP = 5;
const SLOW_S = 1 / 28;
const SMALLEST = 480;
/** a 120 hz screen shows each picture twice: sixty a second is plenty */
const FASTEST_S = 1 / 75;
/** times the graphics card may take the picture away before it gives up */
const LOSSES = 3;

export type MilkdropStatus = 'off' | 'loading' | 'on' | 'failed';

export interface MilkdropState {
  status: MilkdropStatus;
  /** the preset showing */
  name: string;
  favourite: boolean;
  every: Every;
  onlyFavourites: boolean;
  favourites: number;
}

/** the parts of the theater's frame it reads. calm: less motion was asked for */
export type MilkdropFrame = Pick<VizFrame, 'wave' | 'waveFull' | 'dt' | 'idle' | 'onset' | 'q'> & {
  title?: string;
  calm?: boolean;
};

export interface MilkdropDeps {
  create: (width: number, height: number) => Promise<MilkdropEngine>;
  random?: () => number;
}

/** "Geiss - Desert Rose 2" for "_Geiss - Desert Rose 2" */
export function presetTitle(name: string): string {
  return (
    name
      .replace(/^[\s_$]+/, '')
      .replace(/_/g, ' ')
      .trim() || name
  );
}

export class Milkdrop {
  private engine: MilkdropEngine | null = null;
  private program: Program;
  private prefs: Prefs;
  private status: MilkdropStatus = 'off';
  private state: MilkdropState;
  private readonly listeners = new Set<() => void>();
  private readonly samples = new Uint8Array(SAMPLES);
  /** counts up when the engine is let go, so late answers are dropped */
  private life = 0;
  private changing = false;
  private since = 0;
  private due = 0;
  private broke = 0;
  private alpha = 0;
  private title = '';
  private slow = 0;
  private limit = Infinity;
  private drawn = 0;
  private owed = 1;
  private losses = 0;
  private watch: ReturnType<typeof setInterval> | undefined;

  constructor(private readonly deps: MilkdropDeps) {
    this.program = new Program(deps.random);
    this.prefs = readPrefs();
    this.state = this.describe();
  }

  // ── what the player shows and asks for ──────────────────────────────────

  getState = (): MilkdropState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  next = (): void => {
    void this.show(this.program.next(this.pool()));
  };

  previous = (): void => {
    void this.show(this.program.previous());
  };

  toggleFavourite = (): void => {
    const name = this.program.current;
    if (!name) return;
    const had = this.prefs.favourites.includes(name);
    const favourites = had
      ? this.prefs.favourites.filter((n) => n !== name)
      : [...this.prefs.favourites, name];
    this.save({ favourites, onlyFavourites: this.prefs.onlyFavourites && favourites.length > 0 });
  };

  setEvery = (every: Every): void => {
    this.since = 0;
    this.save({ every });
  };

  setOnlyFavourites = (on: boolean): void => {
    this.save({ onlyFavourites: on && this.prefs.favourites.length > 0 });
  };

  // ── drawing ─────────────────────────────────────────────────────────────

  /** draws this frame. ``under`` paints something else: while it's getting
   * ready, while it fades in, and where it can't run at all */
  paint = (
    ctx: CanvasRenderingContext2D,
    w: number,
    h: number,
    S: MilkdropFrame,
    under: () => void,
  ): void => {
    this.drawn = Date.now();
    if (this.status === 'off') void this.begin(w, h);
    const engine = this.engine;
    if (this.status !== 'on' || !engine) {
      under();
      return;
    }
    if (engine.lost()) {
      this.losses += 1;
      this.letGo();
      if (this.losses >= LOSSES) this.setStatus('failed');
      under();
      return;
    }
    const dt = S.dt > 0 ? S.dt : 1 / 60;
    this.keepUp(dt);
    const scale = Math.min(1, this.longest(S.q) / Math.max(w, h));
    engine.resize(Math.max(2, Math.round(w * scale)), Math.max(2, Math.round(h * scale)));
    this.changeWhenDue(S, dt);
    this.owed += dt;
    if (this.owed >= FASTEST_S) {
      const spent = this.owed;
      this.owed = 0;
      try {
        engine.render(this.listen(S), S.calm ? spent * 0.3 : spent);
        this.broke = 0;
      } catch {
        // the next one may be on its way already
        if (!this.changing) this.failed(this.program.current);
        under();
        return;
      }
    }
    if (this.alpha < 1) {
      under();
      this.alpha = Math.min(1, this.alpha + dt / FADE_IN_S);
    }
    ctx.save();
    ctx.globalAlpha = this.alpha;
    ctx.drawImage(engine.canvas, 0, 0, w, h);
    ctx.restore();
  };

  /** the newest 1024 samples of what's playing, or the theater's own quiet
   * wave when nothing is */
  private listen(S: MilkdropFrame): Uint8Array {
    const out = this.samples;
    const full = S.waveFull;
    if (full && full.length >= SAMPLES) out.set(full.subarray(full.length - SAMPLES));
    else {
      const wave = full?.length ? full : S.wave;
      const step = wave.length / SAMPLES;
      for (let i = 0; i < SAMPLES; i++) {
        const at = i * step;
        const a = Math.floor(at);
        const from = wave[a] ?? 128;
        out[i] = from + ((wave[a + 1] ?? from) - from) * (at - a);
      }
    }
    if (S.calm) for (let i = 0; i < SAMPLES; i++) out[i] = 128 + (out[i] - 128) * 0.5;
    return out;
  }

  /** the longest side it draws, by the quality picked and what this machine
   * has managed so far */
  private longest(q: number): number {
    return Math.min(this.limit, q >= 1 ? 1280 : q >= 0.7 ? 960 : 640);
  }

  /** a machine that can't keep up gets a smaller picture, not a slow one */
  private keepUp(dt: number): void {
    this.slow = Math.max(0, this.slow + (dt > SLOW_S ? dt : -dt * 2));
    if (this.slow < 2.5 || !this.engine) return;
    this.slow = 0;
    const now = Math.max(this.engine.canvas.width, this.engine.canvas.height);
    this.limit = Math.max(SMALLEST, Math.round(now * 0.75));
  }

  private changeWhenDue(S: MilkdropFrame, dt: number): void {
    const title = S.title ?? '';
    const song = title !== this.title;
    const first = !this.title;
    this.title = title;
    if (S.idle || this.changing) return;
    const every = this.prefs.every;
    if (every === 'song') {
      if (song && !first) this.next();
      return;
    }
    if (!every) return;
    this.since += dt;
    if (this.since < every) return;
    this.due += dt;
    if (S.onset || this.due >= WAIT_FOR_BEAT_S) this.next();
  }

  // ── getting presets on the screen ───────────────────────────────────────

  private async begin(w: number, h: number): Promise<void> {
    const life = ++this.life;
    this.setStatus('loading');
    let engine: MilkdropEngine;
    try {
      const scale = Math.min(1, 1280 / Math.max(w, h));
      engine = await this.deps.create(
        Math.max(2, Math.round(w * scale)),
        Math.max(2, Math.round(h * scale)),
      );
    } catch {
      // no webgl2, or the files didn't come: the visual underneath stays
      if (life === this.life) this.setStatus('failed');
      this.watchOver();
      return;
    }
    if (life !== this.life) {
      engine.dispose();
      return;
    }
    this.engine = engine;
    this.watchOver();
    this.program.add(engine.names());
    const last = this.prefs.last;
    await this.show(
      this.program.has(last) ? this.program.go(last) : this.program.next(this.pool()),
    );
    // the rest of the presets, one pack after the other, while it plays
    let wanted = last && !this.program.has(last);
    for (;;) {
      const pack = life === this.life ? engine.more() : null;
      if (!pack) return;
      try {
        const names = await pack;
        if (life !== this.life) return;
        this.program.add(names);
        if (wanted && this.program.has(last)) {
          wanted = false;
          if (this.since < 5) await this.show(this.program.go(last));
        }
      } catch {
        /* offline: the presets that came do */
      }
    }
  }

  private async show(name: string): Promise<void> {
    const engine = this.engine;
    if (!name || !engine || this.changing) return;
    const life = this.life;
    this.changing = true;
    this.since = 0;
    this.due = 0;
    try {
      await engine.load(name, this.status === 'on' ? BLEND_S : 0);
    } catch {
      this.changing = false;
      if (life === this.life) this.failed(name);
      return;
    }
    if (life !== this.life) return;
    this.changing = false;
    if (this.status !== 'on') this.alpha = 0;
    this.status = 'on';
    this.save({ last: name });
  }

  /** a preset that breaks is left out, and the next one comes */
  private failed(name: string): void {
    this.program.drop(name);
    this.broke += 1;
    const next = this.broke < GIVE_UP ? this.program.next(this.pool()) : '';
    if (next) {
      void this.show(next);
      return;
    }
    this.letGo();
    this.setStatus('failed');
    this.watchOver();
  }

  private pool(): string[] | undefined {
    return this.prefs.onlyFavourites ? this.prefs.favourites : undefined;
  }

  // ── letting go ──────────────────────────────────────────────────────────

  private watchOver(): void {
    clearInterval(this.watch);
    this.watch = setInterval(() => {
      // picked again after that, it starts over (a failure gets another try)
      if (Date.now() - this.drawn > LET_GO_MS) this.letGo();
    }, LET_GO_MS / 2);
  }

  private letGo(): void {
    this.life += 1;
    clearInterval(this.watch);
    this.engine?.dispose();
    this.engine = null;
    this.changing = false;
    this.broke = 0;
    this.alpha = 0;
    this.since = 0;
    this.owed = 1;
    this.setStatus('off');
  }

  // ── state ───────────────────────────────────────────────────────────────

  private describe(): MilkdropState {
    const name = this.program.current;
    return {
      status: this.status,
      name: name && presetTitle(name),
      favourite: this.prefs.favourites.includes(name),
      every: this.prefs.every,
      onlyFavourites: this.prefs.onlyFavourites,
      favourites: this.prefs.favourites.length,
    };
  }

  private setStatus(status: MilkdropStatus): void {
    this.status = status;
    this.tell();
  }

  private save(change: Partial<Prefs>): void {
    this.prefs = { ...this.prefs, ...change };
    writePrefs(this.prefs);
    this.tell();
  }

  private tell(): void {
    this.state = this.describe();
    for (const l of this.listeners) l();
  }
}
