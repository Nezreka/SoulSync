/**
 * Dual-rumble playback with rapid-event coalescing and automatic stop on
 * disconnect, tab hidden, or window blur (PS5 Remote Play & retro cores).
 */

export interface DualRumbleActuator {
  playEffect?: (
    type: string,
    params: { duration: number; strongMagnitude: number; weakMagnitude: number },
  ) => Promise<string>;
  reset?: () => Promise<string>;
}

export interface RumbleGamepad {
  connected: boolean;
  vibrationActuator?: DualRumbleActuator | null;
}

export interface RumbleControllerOptions {
  /** Minimum interval (ms) between consecutive non-zero rumble updates. */
  coalesceMs?: number;
  /** Effect duration (ms) requested per playEffect call. */
  durationMs?: number;
  /** Resolve the active gamepad to vibrate. */
  getGamepad: () => RumbleGamepad | null;
  /** Whether rumble is currently enabled by the user. */
  isEnabled?: () => boolean;
  now?: () => number;
  setTimer?: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
  clearTimer?: (id: ReturnType<typeof setTimeout>) => void;
}

function clamp01(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(0, Math.min(1, v));
}

export class RumbleController {
  private readonly coalesceMs: number;
  private readonly durationMs: number;
  private readonly getGamepad: () => RumbleGamepad | null;
  private readonly isEnabled: () => boolean;
  private readonly now: () => number;
  private readonly setTimer: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
  private readonly clearTimer: (id: ReturnType<typeof setTimeout>) => void;

  private lastSentAt = -Infinity;
  private pending: { strong: number; weak: number } | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private active = false;
  private disposed = false;

  constructor(opts: RumbleControllerOptions) {
    this.coalesceMs = opts.coalesceMs ?? 30;
    this.durationMs = opts.durationMs ?? 250;
    this.getGamepad = opts.getGamepad;
    this.isEnabled = opts.isEnabled ?? (() => true);
    this.now = opts.now ?? (() => performance.now());
    this.setTimer = opts.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
    this.clearTimer = opts.clearTimer ?? ((id) => clearTimeout(id));
  }

  /** Queue or immediately apply a rumble update (strong = low-freq, weak = high-freq). */
  set(strongRaw: number, weakRaw: number): void {
    if (this.disposed || !this.isEnabled()) return;
    const strong = clamp01(strongRaw);
    const weak = clamp01(weakRaw);

    // Stopping rumble always flushes immediately so motors never stick on.
    if (strong === 0 && weak === 0) {
      this.stop();
      return;
    }

    const elapsed = this.now() - this.lastSentAt;
    if (elapsed >= this.coalesceMs && this.timer === null) {
      this.apply(strong, weak);
      return;
    }

    // Coalesce bursts inside the window: keep only the latest target strength.
    this.pending = { strong, weak };
    if (this.timer === null) {
      const delay = Math.max(1, Math.ceil(this.coalesceMs - elapsed));
      this.timer = this.setTimer(() => {
        this.timer = null;
        if (this.disposed || !this.pending) return;
        const next = this.pending;
        this.pending = null;
        if (!this.isEnabled()) {
          this.stop();
          return;
        }
        this.apply(next.strong, next.weak);
      }, delay);
    }
  }

  /** Immediately silence any active or pending rumble effect. */
  stop(): void {
    if (this.timer !== null) {
      this.clearTimer(this.timer);
      this.timer = null;
    }
    this.pending = null;
    if (!this.active) return;
    this.active = false;
    this.lastSentAt = this.now();
    const pad = this.getGamepad();
    const actuator = pad?.connected ? pad.vibrationActuator : null;
    if (!actuator) return;
    if (typeof actuator.reset === 'function') {
      void actuator.reset().catch(() => {});
    } else if (typeof actuator.playEffect === 'function') {
      void actuator
        .playEffect('dual-rumble', { duration: 0, strongMagnitude: 0, weakMagnitude: 0 })
        .catch(() => {});
    }
  }

  /** Attach automatic stop handlers on window blur and tab visibility hidden. */
  bindWindowGuards(win: Window, doc: Document): () => void {
    const onBlur = () => this.stop();
    const onVisibility = () => {
      if (doc.hidden) this.stop();
    };
    win.addEventListener('blur', onBlur);
    doc.addEventListener('visibilitychange', onVisibility);
    return () => {
      win.removeEventListener('blur', onBlur);
      doc.removeEventListener('visibilitychange', onVisibility);
    };
  }

  dispose(): void {
    this.stop();
    this.disposed = true;
  }

  private apply(strong: number, weak: number): void {
    const pad = this.getGamepad();
    const actuator = pad?.connected ? pad.vibrationActuator : null;
    if (!actuator?.playEffect) return;
    this.lastSentAt = this.now();
    this.active = true;
    void actuator
      .playEffect('dual-rumble', {
        duration: this.durationMs,
        strongMagnitude: strong,
        weakMagnitude: weak,
      })
      .catch(() => {});
  }
}

/**
 * a console's rumble event (ps4 games, and ps5 games without haptics) comes
 * once per change and means "hold this strength until the next one", but the
 * outputs stop on their own (playEffect's duration, the dualsense watchdog).
 * so a held strength is played again every refreshMs until a new event, a
 * stop, or maxMs (a lost stop never buzzes on). haptics-made rumble streams
 * every ~30 ms and is passed straight through.
 */
export class RumbleHold {
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor(
    private readonly play: (strong: number, weak: number) => void,
    private readonly stopAll: () => void,
    private readonly refreshMs = 150,
    private readonly maxMs = 3000,
    private readonly now: () => number = () => performance.now(),
  ) {}

  event(strong: number, weak: number, source?: string): void {
    this.clear();
    this.play(strong, weak);
    if (source === 'haptics' || (strong <= 0 && weak <= 0)) return;
    const since = this.now();
    this.timer = setInterval(() => {
      if (this.now() - since > this.maxMs) {
        this.clear();
        this.stopAll();
        return;
      }
      this.play(strong, weak);
    }, this.refreshMs);
  }

  clear(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
  }
}
