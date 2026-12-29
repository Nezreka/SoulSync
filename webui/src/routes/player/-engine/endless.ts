/**
 * endless: a song that goes on by jumping between moments of itself that
 * sound alike (core/analysis/endless.py finds them, each to the sample).
 *
 * an audio element can't jump without a gap, so from the moment this starts
 * the song is heard from memory: the next piece is set to start on the audio
 * clock, on the very sample, with a fade too short to hear. the element plays
 * on beside it without a sound, for the clock, the lock screen and the pause
 * button, and is put where the sound is after each jump.
 */

/** from here, to there, and how long the two overlap (seconds) */
export type Jump = readonly [at: number, to: number, fade: number];

export interface EndlessPlan {
  suited: boolean;
  why: string | null;
  /** one beat */
  beat: number | null;
  /** the final way back: past it the song would end */
  last: number | null;
  jumps: readonly Jump[];
}

/** how an endless song is going, for whoever draws it */
export interface EndlessNow {
  /** seconds: the song's length, and where in it the sound is */
  length: number;
  at: number;
  /** every way there is */
  jumps: readonly Jump[];
  /** the one it takes next, the one it came by, and how long ago */
  next: Jump | null;
  last: Jump | null;
  since: number;
}

/** beats a piece plays before the next jump, unless the song would end */
const MIN_RUN = 24;
/** a jump is set this long before its moment at least */
const LEAD = 0.15;
/** jumps this recent are likely to be noticed again */
const RECENT = 8;

/** the next jump for a song that is at ``from``. null: past the last way back */
export function pickJump(
  plan: EndlessPlan,
  from: number,
  recent: readonly Jump[],
  random: () => number,
): Jump | null {
  const run = MIN_RUN * (plan.beat ?? 0.5);
  const ahead = plan.jumps.filter(([at]) => at > from + LEAD);
  const later = ahead.filter(([at]) => at >= from + run);
  const ways = later.length ? later : ahead;
  if (!ways.length) return null;
  // the ways out of a place count as one: a place with many isn't the likelier
  const at: Record<number, number> = {};
  for (const w of ways) at[w[0]] = (at[w[0]] ?? 0) + 1;
  const weights = ways.map((w) => {
    const again = recent.lastIndexOf(w);
    const stale = again < 0 ? 1 : 0.05;
    // somewhere just heard is a lesser choice than somewhere else
    const near = recent.slice(-2).some((r) => Math.abs(r[1] - w[1]) < run) ? 0.4 : 1;
    // and sooner is a little likelier than later, so it wanders
    return (stale * near * Math.exp(-(w[0] - from) / (run * 4))) / at[w[0]] + 1e-9;
  });
  let r = random() * weights.reduce((a, b) => a + b, 0);
  for (let i = 0; i < ways.length; i++) {
    r -= weights[i];
    if (r <= 0) return ways[i];
  }
  return ways[ways.length - 1];
}

/** what the sound is played through, and the element's own sound to turn off */
export interface EndlessOut {
  ctx: AudioContext;
  /** where the song joins the element's way out: levelling, eq, boost, visuals */
  into: AudioNode;
  /** the element's own sound */
  dry: AudioParam;
  /** what the element plays right now (its latest samples, in mono) */
  hear?: () => Float32Array | null;
}

interface Piece {
  source: AudioBufferSourceNode;
  gain: GainNode;
  /** the moment on the audio clock, and where in the song it was then */
  since: number;
  from: number;
}

/** taking over from the element: starts this far ahead, fades this long */
const AHEAD = 0.03;
const JOIN = 0.03;

export class EndlessSound {
  private piece: Piece | null = null;
  private next: { jump: Jump; piece: Piece } | null = null;
  private readonly recent: Jump[] = [];
  private readonly master: GainNode;

  /** when it would have begun at the song's start, had it never jumped */
  private began = 0;

  constructor(
    private readonly out: EndlessOut,
    private readonly song: AudioBuffer,
    private readonly plan: EndlessPlan,
    /** it's somewhere else in the song now */
    private readonly landed: (at: number) => void,
    private readonly random: () => number = Math.random,
  ) {
    this.master = out.ctx.createGain();
    this.master.connect(out.into);
  }

  get playing() {
    return this.piece !== null;
  }

  /** where in the song it is */
  at(): number {
    const p = this.piece;
    return p ? p.from + Math.max(0, this.out.ctx.currentTime - p.since) : 0;
  }

  now(): EndlessNow {
    const { piece, recent } = this;
    return {
      length: this.song.duration,
      at: this.at(),
      jumps: this.plan.jumps,
      next: this.next?.jump ?? null,
      last: recent.at(-1) ?? null,
      since: piece ? Math.max(0, this.out.ctx.currentTime - piece.since) : 0,
    };
  }

  /** how much of the song has been heard, for the listening history */
  heard(): number {
    return this.piece ? this.out.ctx.currentTime - this.began : 0;
  }

  volume(v: number) {
    const now = this.out.ctx.currentTime;
    if (this.piece) this.master.gain.setTargetAtTime(v, now, 0.01);
    else this.master.gain.setValueAtTime(v, now); // before it's heard: at once
  }

  /** the element is at about ``near`` and heard: take over from it. false: from
   *  here the song only goes on to its end, so it stays with the element */
  begin(near: number): boolean {
    this.drop();
    const { ctx, dry, hear } = this.out;
    if (!pickJump(this.plan, near, [], () => 0)) return false;
    // an element's clock is some milliseconds off what comes out of it: listen
    const { heard, at: then } = hear
      ? listen(() => ctx.currentTime, hear)
      : { heard: null, at: ctx.currentTime };
    const from = (heard && whereIs(heard, this.song, near)) ?? near;
    // looking took a moment, and the song went on
    const start = Math.max(then, ctx.currentTime) + AHEAD;
    this.piece = this.make(from + start - then, start, JOIN, 'linear');
    this.began = then - from;
    dry.cancelScheduledValues(then);
    dry.setValueAtTime(1, start);
    dry.linearRampToValueAtTime(0, start + JOIN);
    this.ahead();
    return true;
  }

  /** give the sound back to the element (``soft``: it's playing, so fade over).
   *  where the song was, for the element to go on from */
  end(soft = false): number {
    const at = this.at();
    if (!this.piece) return at;
    const { ctx, dry } = this.out;
    const now = ctx.currentTime;
    this.drop(soft ? JOIN : 0);
    dry.cancelScheduledValues(now);
    dry.setValueAtTime(soft ? 0 : 1, now);
    if (soft) dry.linearRampToValueAtTime(1, now + JOIN);
    return at;
  }

  private drop(over = 0) {
    const now = this.out.ctx.currentTime;
    for (const p of [this.piece, this.next?.piece]) {
      if (!p) continue;
      const { source, gain } = p;
      source.onended = () => gain.disconnect();
      if (over && p === this.piece) {
        gain.gain.cancelScheduledValues(now);
        gain.gain.setValueAtTime(1, now);
        gain.gain.linearRampToValueAtTime(0, now + over);
        source.stop(now + over);
      } else {
        source.stop();
        gain.disconnect();
      }
    }
    this.piece = null;
    this.next = null;
  }

  private make(from: number, when: number, fade: number, shape: 'linear' | 'power'): Piece {
    const { ctx } = this.out;
    const source = ctx.createBufferSource();
    const gain = ctx.createGain();
    source.buffer = this.song;
    // a gain starts at full: one sample of that before its fade begins is a click
    gain.gain.value = 0;
    source.connect(gain).connect(this.master);
    if (shape === 'linear') {
      gain.gain.setValueAtTime(0, when);
      gain.gain.linearRampToValueAtTime(1, when + fade);
    } else gain.gain.setValueCurveAtTime(curve(true, fade), when, fade);
    source.start(when, from);
    return { source, gain, since: when, from };
  }

  /** set the next jump on the audio clock now: no timer is quick enough, and a
   *  tab in the background hardly has any */
  private ahead() {
    const p = this.piece;
    if (!p) return;
    const jump = pickJump(this.plan, this.at(), this.recent, this.random);
    if (!jump) return; // it plays to its end, and the element beside it ends
    const [at, to, fade] = jump;
    const when = p.since + (at - p.from);
    const piece = this.make(to, when, fade, 'power');
    p.gain.gain.setValueCurveAtTime(curve(false, fade), when, fade);
    p.source.stop(when + fade);
    this.next = { jump, piece };
    p.source.onended = () => {
      if (this.next?.piece !== piece) return;
      p.gain.disconnect();
      this.piece = piece;
      this.next = null;
      this.recent.push(jump);
      if (this.recent.length > RECENT) this.recent.shift();
      this.ahead();
      this.landed(this.at());
    };
  }
}

/** the shortest fades are between places whose waves lie on each other */
const SAME_WAVE = 0.02;

/** in or out, with the two always as loud together: the same wave adds up as
 *  it is, two that only sound alike by their power */
function curve(up: boolean, fade: number): Float32Array<ArrayBuffer> {
  const out = new Float32Array(33);
  for (let i = 0; i < out.length; i++) {
    const x = (up ? i : 32 - i) / 32;
    out[i] = fade < SAME_WAVE ? x : Math.sin((x * Math.PI) / 2);
  }
  return out;
}

/** what was played last, and the clock at that very moment: the sound moves on
 *  in steps, and one between the two readings would put them apart */
export function listen<T>(clock: () => number, hear: () => T) {
  let at = clock();
  let heard = hear();
  for (let n = 0; n < 20 && clock() !== at; n++) {
    at = clock();
    heard = hear();
  }
  return { heard, at };
}

/**
 * where in the song ``heard`` (what was played last) ends, in seconds, looked
 * for around ``near``. null: it isn't there, or it's too quiet to tell.
 */
export function whereIs(
  heard: Float32Array,
  song: AudioBuffer,
  near: number,
  reach = 0.2,
): number | null {
  const n = heard.length;
  const first = Math.round((near - reach) * song.sampleRate) - n;
  const lags = Math.round(2 * reach * song.sampleRate);
  const around = new Float32Array(lags + n);
  for (let c = 0; c < song.numberOfChannels; c++) {
    const data = song.getChannelData(c);
    for (let i = Math.max(0, -first); i < around.length && first + i < data.length; i++)
      around[i] += data[first + i] / song.numberOfChannels;
  }
  // coarsely everywhere, then to the sample around the best few: a note is much
  // like itself one wave on, and coarsely that can look the better one
  const coarse = matches(thin(heard), thin(around), 0, Math.floor(lags / THIN));
  let fine = { lag: 0, match: 0 };
  for (const lag of peaks(coarse)) {
    const at = lag * THIN;
    const here = matches(heard, around, Math.max(0, at - THIN), Math.min(lags, at + THIN));
    for (const [i, match] of here.entries())
      if (match > fine.match) fine = { lag: Math.max(0, at - THIN) + i, match };
  }
  return fine.match < 0.8 ? null : (first + fine.lag + n) / song.sampleRate;
}

const LOOK_AT = 12;
/** the best places of a coarse look, best first */
function peaks(match: number[]): number[] {
  return match
    .map((m, i) => [m, i] as const)
    .filter(([m, i]) => m > 0.5 && m >= (match[i - 1] ?? 0) && m >= (match[i + 1] ?? 0))
    .sort((a, b) => b[0] - a[0])
    .slice(0, LOOK_AT)
    .map(([, i]) => i);
}

const THIN = 8;
function thin(x: Float32Array): Float32Array {
  const out = new Float32Array(Math.floor(x.length / THIN));
  for (let i = 0; i < out.length; i++)
    for (let k = 0; k < THIN; k++) out[i] += x[i * THIN + k] / THIN;
  return out;
}

/** how well ``a`` fits ``b`` at each lag (1: the same) */
function matches(a: Float32Array, b: Float32Array, from: number, to: number): number[] {
  let own = 0;
  for (const v of a) own += v * v;
  const out: number[] = [];
  for (let lag = from; lag <= to && lag + a.length <= b.length; lag++) {
    let dot = 0;
    let there = 0;
    for (let i = 0; i < a.length; i++) {
      dot += a[i] * b[lag + i];
      there += b[lag + i] * b[lag + i];
    }
    out.push(dot / (Math.sqrt(own * there) + 1e-6));
  }
  return out;
}
