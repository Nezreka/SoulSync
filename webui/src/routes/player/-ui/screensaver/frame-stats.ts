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
/** how often a saver held at the half rate tries the full rate again, ms */
export const REPROBE_MS = 45_000;
/** callbacks skipped after a reset just to time the display's vsync */
export const VSYNC_PROBE_FRAMES = 4;
/** a frame whose script work is under this leaves room for the full rate, ms */
const LIGHT_WORK_MS = 8;

/**
 * the saver's cadence. every animation-frame callback asks shouldDraw;
 * the pacer answers from what it has seen. it learns the display's
 * vsync period from the gaps that follow skipped callbacks (a few
 * skipped on purpose after each reset, then the half rate's own
 * skips): a skip costs nothing, so each such gap is one vsync, where a
 * drawn frame's gap is however many vsyncs it took. so a 50 hz european shield, a 24 hz match-frame-rate film
 * mode and a 75 hz monitor are all judged against their own refresh,
 * not 60's. then:
 * - every vsync while the device keeps up (median frame under vsync +
 *   5.5 ms: ~22 ms at 60 hz);
 * - otherwise every other vsync, an even half rate, so the motion moves
 *   in equal steps instead of alternating one, two and three vsyncs.
 *   never below ~24 fps: a 24 or 25 hz display keeps every vsync;
 * - when even that slips (median over two vsyncs + 3 ms) while the
 *   script had time to spare (step + draw under 60% of the frame, so
 *   the raster is what's late, and fewer pixels is what helps), one
 *   step down the density ladder per window, never below the floor.
 *   a frame late because the script is slow keeps its density.
 * the half rate isn't forever: while the script's work stays light the
 * pacer tries the full rate again for a window every 45 s, and a
 * resume (the saver hidden and shown again) starts from the full rate.
 * density never steps back up while the saver is open: flip-flopping
 * the resolution would read as a flicker.
 */
export class FramePacer {
  /** 1 = every vsync, 2 = every other one */
  divisor: 1 | 2 = 1;
  /** index into DENSITY_STEPS */
  step = 0;
  private windowStart = 0;
  private intervals: number[] = [];
  private works: number[] = [];
  private lastDraw = 0;
  private lastCallback = 0;
  private lastSkipped = false;
  /** gaps that followed a skipped callback: a skip costs nothing, so each is one vsync */
  private raw: number[] = [];
  private probe = VSYNC_PROBE_FRAMES;
  private nextReprobe = 0;
  private reprobing = false;

  constructor(
    private readonly onDensity: (dpr: number) => void = () => {},
    private readonly window = PACE_WINDOW_MS,
  ) {}

  get density(): number {
    return DENSITY_STEPS[this.step];
  }

  /** the display's vsync period, ms: the median gap after a skipped callback (60 hz until known) */
  get vsync(): number {
    if (this.raw.length < 3) return 1000 / 60;
    return Math.min(1000 / 20, Math.max(1000 / 250, percentile(this.raw, 0.5)));
  }

  /** a fresh start (the saver opened or came back): full rate, vsync re-learnt */
  reset(t: number) {
    this.windowStart = t;
    this.intervals = [];
    this.works = [];
    this.lastDraw = 0;
    this.lastCallback = 0;
    this.lastSkipped = false;
    this.raw = [];
    this.probe = VSYNC_PROBE_FRAMES;
    this.divisor = 1;
    this.reprobing = false;
    this.nextReprobe = t + REPROBE_MS;
  }

  /** how long the frame just drawn took the script (step + draw), ms */
  drew(ms: number) {
    this.works.push(ms);
  }

  /**
   * called on every animation frame with its timestamp: draw now?
   * at the half rate a callback that lands early skips; one a few ms
   * short of two vsyncs still draws, so jitter never turns two into three.
   */
  shouldDraw(t: number): boolean {
    // a drawn frame's gap is however many vsyncs the frame took; the
    // gap after a skipped callback is exactly one
    if (this.lastSkipped && t > this.lastCallback) {
      this.raw.push(t - this.lastCallback);
      if (this.raw.length > 60) this.raw.shift();
    }
    this.lastCallback = t;
    this.lastSkipped = this.decide(t) === false;
    return !this.lastSkipped;
  }

  private decide(t: number): boolean {
    if (this.probe > 0) {
      // the first few callbacks after a reset draw nothing, just to
      // time the vsync, whatever a frame of the scene costs
      this.probe--;
      return false;
    }
    if (!this.lastDraw) {
      this.lastDraw = t;
      this.windowStart = t;
      return true;
    }
    const gap = t - this.lastDraw;
    const vsync = this.vsync;
    if (this.divisor === 2 && gap < 2 * vsync - 6) return false;
    this.intervals.push(gap);
    this.lastDraw = t;
    if (t - this.windowStart >= this.window) this.judge(t, vsync);
    return true;
  }

  private judge(t: number, vsync: number) {
    const med = percentile(this.intervals, 0.5);
    const work = this.works.length ? percentile(this.works, 0.5) : 0;
    this.intervals = [];
    this.works = [];
    this.windowStart = t;
    const halfAllowed = 2 * vsync <= 1000 / 24 + 1;
    if (this.divisor === 1) {
      if (halfAllowed && med > vsync + 5.5) {
        this.divisor = 2;
        this.reprobing = false;
        this.nextReprobe = t + REPROBE_MS;
        return;
      }
      if (this.reprobing) {
        // the full rate held: stay
        this.reprobing = false;
        return;
      }
      if (halfAllowed) return;
    } else if (work < LIGHT_WORK_MS && t >= this.nextReprobe) {
      this.divisor = 1;
      this.reprobing = true;
      return;
    }
    const rasterBound = work < med * 0.6;
    if (med > 2 * vsync + 3 && rasterBound && this.step < DENSITY_STEPS.length - 1) {
      this.step++;
      this.onDensity(this.density);
    }
  }
}
