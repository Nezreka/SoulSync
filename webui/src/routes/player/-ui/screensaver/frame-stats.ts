/**
 * frame timing for the saver: the dev readout behind ?ssfps=1 (frame
 * times plus where a frame's draw time went, section by section) and
 * the pacer that keeps a slow device on an even cadence (a steady 30
 * instead of a jittery 22-45) and steps the canvas density down when
 * even 30 is out of reach. pure: no canvas, no dom, so tests drive it
 * with made-up timestamps.
 */

/** a frame's section marks; the renderer calls it only when the readout is on */
export interface FrameProbe {
  /** a frame's draw starts */
  begin(): void;
  /** the time since the last mark (or begin) went to this section */
  mark(label: string): void;
  /** the frame's draw is done */
  end(): void;
}

const now = () => performance.now();

/** the value at fraction p of the sorted samples (p in 0..1) */
export function percentile(samples: readonly number[], p: number): number {
  if (!samples.length) return 0;
  const s = [...samples].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.max(0, Math.floor(p * s.length)))];
}

/**
 * the ?ssfps=1 probe: keeps the last couple of seconds of frame
 * intervals, draw times and per-section draw times for the readout
 */
export class FrameStats implements FrameProbe {
  /** ms between frames that drew */
  frames: number[] = [];
  /** ms spent inside draw */
  draws: number[] = [];
  /** ms per section, summed over the window */
  sections = new Map<string, number>();
  /** frames in the sections window */
  sectionFrames = 0;
  private last = 0;
  private start = 0;
  private prevFrame = 0;

  constructor(
    private readonly keep = 240,
    private readonly clock: () => number = now,
  ) {}

  begin() {
    const t = this.clock();
    if (this.prevFrame) push(this.frames, t - this.prevFrame, this.keep);
    this.prevFrame = t;
    this.start = this.last = t;
  }

  mark(label: string) {
    const t = this.clock();
    this.sections.set(label, (this.sections.get(label) ?? 0) + t - this.last);
    this.last = t;
  }

  end() {
    const t = this.clock();
    if (t > this.last) this.mark('other');
    push(this.draws, t - this.start, this.keep);
    this.sectionFrames++;
  }

  /** the readout's text, and a fresh window for the section split */
  report(): string {
    const fps = this.frames.length ? 1000 / percentile(this.frames, 0.5) : 0;
    const lines = [
      `${fps.toFixed(0)} fps  frame ${percentile(this.frames, 0.5).toFixed(1)} / p95 ${percentile(this.frames, 0.95).toFixed(1)} ms`,
      `draw ${percentile(this.draws, 0.5).toFixed(1)} / p95 ${percentile(this.draws, 0.95).toFixed(1)} ms`,
    ];
    const n = Math.max(1, this.sectionFrames);
    const rows = [...this.sections].sort((a, b) => b[1] - a[1]).slice(0, 12);
    for (const [k, v] of rows) lines.push(`${(v / n).toFixed(2).padStart(6)}  ${k}`);
    this.sections.clear();
    this.sectionFrames = 0;
    return lines.join('\n');
  }
}

function push(list: number[], v: number, keep: number) {
  list.push(v);
  if (list.length > keep) list.splice(0, list.length - keep);
}

/** the densities the pacer steps through, sharpest first */
export const DENSITY_STEPS = [1.5, 1.25, 1];
/** how long the pacer watches before it judges, ms */
export const PACE_WINDOW_MS = 2000;
/** frame budgets: 60 needs ~16.7 ms frames, 30 needs ~33.3 */
const FULL_RATE_MS = 1000 / 60;
const HALF_RATE_MS = 1000 / 30;

/**
 * the saver's cadence. every animation-frame callback asks shouldDraw;
 * the pacer answers from the intervals it has seen:
 * - full rate while the device keeps up (median frame under ~22 ms,
 *   about 45 fps);
 * - otherwise a steady 30: draw every other vsync, so the motion moves
 *   in even steps instead of alternating 16/33/50 ms jumps;
 * - and when even 30 slips (median over ~36 ms at the half rate) while
 *   the script had time to spare (its draw under 60% of the frame, so
 *   the raster is what's late, and fewer pixels is what helps), one
 *   step down the density ladder per window, never below the floor.
 *   a frame that's late because the script itself is slow keeps its
 *   density: fewer pixels wouldn't make it any faster.
 * it never steps back up while the saver is open: a device that
 * couldn't hold the rate once will again, and flip-flopping the
 * resolution would read as a flicker.
 */
export class FramePacer {
  /** 1 = every vsync, 2 = every other one */
  divisor: 1 | 2 = 1;
  /** index into DENSITY_STEPS */
  step = 0;
  private windowStart = 0;
  private intervals: number[] = [];
  private draws: number[] = [];
  private lastDraw = 0;

  constructor(
    private readonly onDensity: (dpr: number) => void = () => {},
    private readonly window = PACE_WINDOW_MS,
  ) {}

  get density(): number {
    return DENSITY_STEPS[this.step];
  }

  /** a fresh judgement window (the saver resumed or the scene changed) */
  reset(t: number) {
    this.windowStart = t;
    this.intervals = [];
    this.draws = [];
    this.lastDraw = 0;
  }

  /** how long the frame just drawn took the script, ms */
  drew(ms: number) {
    this.draws.push(ms);
  }

  /**
   * called on every animation frame with its timestamp: draw now?
   * at the half rate a callback that lands early skips; one that's a
   * few ms short of the 33 ms mark still draws, so vsync jitter
   * never turns a 33 into a 50.
   */
  shouldDraw(t: number): boolean {
    if (!this.lastDraw) {
      this.lastDraw = t;
      if (!this.windowStart) this.windowStart = t;
      return true;
    }
    const gap = t - this.lastDraw;
    if (this.divisor === 2 && gap < HALF_RATE_MS - 6) return false;
    this.intervals.push(gap);
    this.lastDraw = t;
    if (t - this.windowStart >= this.window) this.judge(t);
    return true;
  }

  private judge(t: number) {
    const med = percentile(this.intervals, 0.5);
    const script = this.draws.length ? percentile(this.draws, 0.5) : 0;
    this.intervals = [];
    this.draws = [];
    this.windowStart = t;
    if (this.divisor === 1) {
      if (med > FULL_RATE_MS + 5.5) this.divisor = 2;
      return;
    }
    const rasterBound = script < med * 0.6;
    if (med > HALF_RATE_MS + 3 && rasterBound && this.step < DENSITY_STEPS.length - 1) {
      this.step++;
      this.onDensity(this.density);
    }
  }
}
