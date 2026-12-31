/**
 * the dials beside the equalizer, for what its bands can't do. the app has the
 * same ones, and they sound the same.
 *
 * all of it is made of the browser's own audio parts. a worklet could run the
 * app's code as it is, but browsers have those with https only, and most
 * people open their server without.
 */

export type EffectId = 'bass' | 'punch' | 'air' | 'width' | 'room';

/** how far each is turned, 0 to 100. balance: -100 is only left, 100 only right */
export type Effects = Record<EffectId, number> & { balance: number };

export const EFFECTS: readonly { id: EffectId; label: string; says: string }[] = [
  {
    id: 'bass',
    label: 'Deep bass',
    says: "Fuller at the bottom. Small speakers hear bass they can't play.",
  },
  { id: 'punch', label: 'Punch', says: 'Drums and plucks hit harder.' },
  { id: 'air', label: 'Air', says: 'Brings back the shine at the top that small files lose.' },
  { id: 'width', label: 'Width', says: 'Spreads the song out. The bass stays in the middle.' },
  { id: 'room', label: 'Room', says: 'Puts the song in a room around you.' },
];

export const NO_EFFECTS: Effects = { bass: 0, punch: 0, air: 0, width: 0, room: 0, balance: 0 };

export const anyEffect = (e: Effects): boolean => e.balance !== 0 || EFFECTS.some((x) => e[x.id]);

/** what they're at, in a line. null: all off */
export function effectsLine(e: Effects): string | null {
  const on = EFFECTS.filter(({ id }) => e[id]).map(({ id, label }) => `${label} ${e[id]}`);
  if (e.balance) on.push(`Balance ${e.balance < 0 ? 'left' : 'right'} ${Math.abs(e.balance)}`);
  return on.join(', ') || null;
}

const whole = (v: unknown, least: number) =>
  Math.round(Math.max(least, Math.min(100, Number(v) || 0))) || 0;

export function cleanEffects(raw: unknown): Effects {
  const from = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  const clean = { ...NO_EFFECTS, balance: whole(from.balance, -100) };
  for (const { id } of EFFECTS) clean[id] = whole(from[id], 0);
  return clean;
}

// ── the parts ───────────────────────────────────────────────────────────────

/** nothing comes out louder than this */
export const LOUDEST = 0.985;
const { exp, log, PI, SQRT1_2, tanh } = Math;

const gain = (ctx: BaseAudioContext, value = 1) => {
  const g = ctx.createGain();
  g.gain.value = value;
  return g;
};

/** both sides as one, or one as both */
function sides(ctx: BaseAudioContext, count: 1 | 2, value = 1) {
  const g = gain(ctx, value);
  g.channelCount = count;
  g.channelCountMode = 'explicit';
  return g;
}

/** one after the other. gives back the last */
function row(...nodes: AudioNode[]): AudioNode {
  return nodes.reduce((from, to) => from.connect(to));
}

/** everything under ``hz``, or over it, gently */
function slope(ctx: BaseAudioContext, hz: number, high = false) {
  const keep = exp((-2 * PI * hz) / ctx.sampleRate);
  return ctx.createIIRFilter(high ? [keep, -keep] : [1 - keep], [1, -keep]);
}

/** the same, steeper. ``q`` 0.5 never swings past what it follows */
function steep(ctx: BaseAudioContext, type: 'lowpass' | 'highpass', hz: number, q = SQRT1_2) {
  const f = ctx.createBiquadFilter();
  f.type = type;
  f.frequency.value = Math.min(hz, ctx.sampleRate * 0.49);
  f.Q.value = 20 * Math.log10(q); // these two have it in dB
  return f;
}

const curves = new Map<string, Float32Array<ArrayBuffer>>();
/** a sound with every sample put through ``f``. it takes -1 to 1, the rest is cut off */
function shaped(ctx: BaseAudioContext, name: string, f: (x: number) => number, points = 4097) {
  let curve = curves.get(name);
  if (!curve) {
    const mid = (points - 1) / 2;
    curve = Float32Array.from({ length: points }, (_, i) => f((i - mid) / mid));
    curves.set(name, curve);
  }
  const s = ctx.createWaveShaper();
  s.curve = curve;
  return s;
}

/** lets every tone through as loud as it was, each a little later than the next */
function around(seconds: number, k: number, rate: number) {
  const line = new Float64Array(Math.floor(seconds * rate));
  let at = 0;
  return (x: number) => {
    const was = line[at];
    line[at] = x + was * k;
    const out = was - line[at] * k;
    if (++at === line.length) at = 0;
    return out;
  };
}

/** everything over ``hz``, a sample at a time */
function over(hz: number, rate: number) {
  const keep = exp((-2 * PI * hz) / rate);
  let low = 0;
  return (x: number) => {
    low = x * (1 - keep) + low * keep;
    return x - low;
  };
}

/**
 * echoes are calculated once, as the answer to a single clap, and every song is
 * played through that. a loop of the browser's own delays would do too, but
 * each browser keeps time in those a little differently, and not even the same
 * way twice.
 */
const answers = new WeakMap<BaseAudioContext, Map<string, AudioBuffer>>();
function answer(
  ctx: BaseAudioContext,
  name: string,
  seconds: number,
  channels: 1 | 2,
  make: (rate: number) => (clap: number) => readonly number[],
): ConvolverNode {
  const have = answers.get(ctx) ?? new Map<string, AudioBuffer>();
  answers.set(ctx, have);
  let buffer = have.get(name);
  if (!buffer) {
    const rate = ctx.sampleRate;
    buffer = ctx.createBuffer(channels, Math.ceil(rate * seconds), rate);
    const out = Array.from({ length: channels }, (_, c) => buffer!.getChannelData(c));
    const next = make(rate);
    for (let i = 0; i < buffer.length; i++) {
      const heard = next(i ? 0 : 1);
      out.forEach((side, c) => (side[i] = heard[c]));
    }
    have.set(name, buffer);
  }
  const node = ctx.createConvolver();
  node.normalize = false;
  node.buffer = buffer;
  return node;
}

/** sides of its own, for a song that has none */
function spread(rate: number) {
  const steps = [over(420, rate), ...[0.0047, 0.0079, 0.0113].map((s) => around(s, 0.62, rate))];
  return (clap: number) => [steps.reduce((x, f) => f(x), clap)];
}

/** eight echoes that feed each other, duller every time around, as walls do */
function walls(rate: number) {
  const lasts = 0.95; // seconds until it's 60 dB down
  const lines = [0.0231, 0.0277, 0.0313, 0.0361, 0.0403, 0.0449, 0.0493, 0.0547].map(
    (s) => new Float64Array(Math.floor(s * rate) | 1),
  );
  const back = lines.map((l) => 10 ** ((-3 * l.length) / rate / lasts));
  const dull = lines.map(() => 0);
  const dulls = 1 - exp((-2 * PI * 5200) / rate);
  const wait = new Float64Array(Math.floor(0.013 * rate));
  const steps = [over(190, rate), around(0.0051, 0.6, rate), around(0.0019, 0.6, rate)];
  let i = 0;
  return (clap: number) => {
    const late = wait[i % wait.length];
    wait[i % wait.length] = clap;
    const x = steps.reduce((v, f) => f(v), late);
    const heard = lines.map((line, n) => {
      dull[n] += (line[i % line.length] - dull[n]) * dulls;
      return dull[n] * back[n];
    });
    const all = heard.reduce((a, b) => a + b) * 0.25;
    lines.forEach((line, n) => (line[i % line.length] = heard[n] - all + x * 0.35));
    i++;
    return [heard[0] - heard[2] + heard[4] - heard[6], heard[1] - heard[3] + heard[5] - heard[7]];
  };
}

// ── a dial and what it lets in ──────────────────────────────────────────────

/** what an effect adds to the song. it's only calculated while its dial is up */
interface Part {
  from: AudioNode;
  into: AudioNode;
  /** what the dial turns */
  dials: { param: AudioParam; at: (k: number) => number }[];
  on: boolean;
  off?: ReturnType<typeof setTimeout>;
}

const GLIDE = 0.045;

function glide(ctx: BaseAudioContext, param: AudioParam, to: number, instant: boolean) {
  const now = ctx.currentTime;
  if (instant) param.setValueAtTime(to, now);
  else param.setTargetAtTime(to, now, GLIDE);
}

/** more of the lowest, and its overtones: an ear puts the bass they belong to back in */
function bassOf(ctx: BaseAudioContext, from: AudioNode, to: AudioNode): Part {
  const into = sides(ctx, 1);
  const k = gain(ctx, 0);
  row(into, slope(ctx, 85), gain(ctx, 1.05), k);
  const over = shaped(ctx, 'bass', (x) => tanh(x * 3.2) * 0.42 + Math.abs(x) * 0.7);
  row(
    into,
    steep(ctx, 'lowpass', 115),
    over,
    steep(ctx, 'highpass', 105),
    steep(ctx, 'lowpass', 330),
    gain(ctx, 0.9),
    k,
  );
  k.connect(to);
  return { from, into, dials: [{ param: k.gain, at: (v) => v }], on: false };
}

/** the same sound twice, a quarter of a wave apart whatever the tone: squared
 *  and added up that's how loud it is, with none of the wave left in it */
const QUARTER = [
  [0.6923878, 0.9360654322959, 0.988229522686, 0.9987488452737],
  [0.4021921162426, 0.856171088242, 0.9722909545651, 0.9952884791278],
];
const QUIET = 0.006;

/** louder for the moment something starts: how far the sound is ahead of what it just was */
function punchOf(ctx: BaseAudioContext, from: AudioNode, to: AudioParam): Part {
  const into = sides(ctx, 1);
  const power = gain(ctx, 0.5);
  QUARTER.forEach((set, i) => {
    const turned = set.map((a) => ctx.createIIRFilter([a * a, 0, -1], [1, 0, -a * a]));
    const late = i ? [] : [ctx.createIIRFilter([0, 1], [1, 0])];
    row(
      into,
      ...turned,
      ...late,
      shaped(ctx, 'square', (x) => x * x),
      power,
    );
  });
  const level = (hz: number, k: number) => {
    const f = steep(ctx, 'lowpass', hz, 0.5);
    const loud = shaped(ctx, 'level', (x) => 0.5 * log(2 * Math.max(0, x) + QUIET * QUIET), 65_537);
    return row(power, f, loud, gain(ctx, k));
  };
  const ahead = shaped(ctx, 'ahead', (x) => Math.max(0, Math.min(1, exp(x) - 1.18)));
  level(110, 1).connect(ahead);
  level(8, -1).connect(ahead);
  const k = gain(ctx, 0);
  ahead.connect(k).connect(to);
  return { from, into, dials: [{ param: k.gain, at: (v) => v * 0.75 }], on: false };
}

/** the top a little up, and new overtones above it, made from what's under them */
function airOf(ctx: BaseAudioContext, from: AudioNode, to: AudioNode): Part {
  const into = sides(ctx, 2);
  const k = gain(ctx, 0);
  row(into, slope(ctx, 7500, true), gain(ctx, 0.55), k);
  // turned up the right way round, a wave is the octave above it
  const over = shaped(ctx, 'air', Math.abs);
  over.oversample = '4x';
  row(
    into,
    steep(ctx, 'highpass', 4600),
    steep(ctx, 'lowpass', 9500),
    over,
    steep(ctx, 'highpass', 8800),
    gain(ctx, 0.9),
    k,
  );
  k.connect(to);
  return { from, into, dials: [{ param: k.gain, at: (v) => v }], on: false };
}

/** the difference between the two sides, up. a song that has none gets some of
 *  its own; played in mono it's all gone again */
function widthOf(ctx: BaseAudioContext, from: AudioNode, to: AudioNode): Part {
  const into = sides(ctx, 2);
  const mid = sides(ctx, 1);
  const side = gain(ctx);
  const split = ctx.createChannelSplitter(2);
  into.connect(split);
  split.connect(gain(ctx, 0.5), 0).connect(side);
  split.connect(gain(ctx, -0.5), 1).connect(side);
  into.connect(mid);
  const wide = gain(ctx, 0);
  row(side, slope(ctx, 210, true), gain(ctx, 0.85), wide);
  row(mid, answer(ctx, 'spread', 0.35, 1, spread), gain(ctx, 0.3), wide);
  const both = ctx.createChannelMerger(2);
  wide.connect(both, 0, 0);
  wide.connect(gain(ctx, -1)).connect(both, 0, 1);
  both.connect(to);
  const less = gain(ctx, 0);
  mid.connect(less).connect(to);
  return {
    from,
    into,
    dials: [
      { param: wide.gain, at: (v) => v },
      { param: less.gain, at: (v) => v * -0.1 },
    ],
    on: false,
  };
}

function roomIn(ctx: BaseAudioContext, from: AudioNode, to: AudioNode): Part {
  const into = sides(ctx, 1);
  const k = gain(ctx, 0);
  row(into, answer(ctx, 'room', 1.4, 2, walls), k, to);
  return { from, into, dials: [{ param: k.gain, at: (v) => v * v * 0.62 }], on: false };
}

/** sees a peak coming and is down by the time it's there. the little that still
 *  gets past is rounded off */
function limited(ctx: BaseAudioContext, from: AudioNode): AudioNode {
  const c = ctx.createDynamicsCompressor();
  const [least, ratio] = [-1.5, 20];
  c.threshold.value = least;
  c.knee.value = 0;
  c.ratio.value = ratio;
  c.attack.value = 0.001;
  c.release.value = 0.09;
  // a browser's compressor turns everything up by this much on its own
  const up = -(least - least / ratio) * 0.6;
  const from2 = 0.86;
  const over = LOUDEST - from2;
  const top = shaped(
    ctx,
    'top',
    (x) => {
      const v = Math.abs(x) * 2;
      return Math.sign(x) * (v <= from2 ? v : from2 + over * tanh((v - from2) / over));
    },
    8193,
  );
  return row(from, c, gain(ctx, 0.5 * 10 ** (-up / 20)), top);
}

export interface EffectRack {
  input: AudioNode;
  output: AudioNode;
  /** ``instant``: nothing is playing through it yet, so there's no click to be heard */
  turn: (to: Effects, instant?: boolean) => void;
}

/** the song goes straight through it. each dial adds its own on the way */
export function buildEffects(ctx: BaseAudioContext): EffectRack {
  const input = sides(ctx, 2);
  const [low, wide, room] = [sides(ctx, 2), sides(ctx, 2), sides(ctx, 2)];
  const hit = sides(ctx, 2);
  const top = sides(ctx, 2);
  row(input, low, hit, top, wide, room);
  const parts: Record<EffectId, Part> = {
    bass: bassOf(ctx, input, low),
    punch: punchOf(ctx, input, hit.gain),
    air: airOf(ctx, hit, top),
    width: widthOf(ctx, top, wide),
    room: roomIn(ctx, wide, room),
  };
  // the side you turn away from gets quieter, the other one stays as it is
  const split = ctx.createChannelSplitter(2);
  const output = ctx.createChannelMerger(2);
  limited(ctx, room).connect(split);
  const ears = [0, 1].map((i) => {
    const g = gain(ctx);
    split.connect(g, i);
    g.connect(output, 0, i);
    return g;
  });
  return {
    input,
    output,
    turn(to, instant = false) {
      for (const { id } of EFFECTS) {
        const part = parts[id];
        const k = to[id] / 100;
        clearTimeout(part.off);
        if (k && !part.on) part.from.connect(part.into);
        else if (!k && part.on)
          part.off = setTimeout(() => {
            part.from.disconnect(part.into);
            part.on = false;
          }, 900);
        part.on ||= k > 0;
        for (const { param, at } of part.dials) glide(ctx, param, at(k), instant);
      }
      const b = to.balance / 100;
      glide(ctx, ears[0].gain, Math.min(1, 1 - b), instant);
      glide(ctx, ears[1].gain, Math.min(1, 1 + b), instant);
    },
  };
}
