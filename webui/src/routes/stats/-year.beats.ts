/**
 * The reel's cuts on the beat.
 *
 * The year story plays one of your own songs. Before recording, its audio is
 * decoded here in the browser and its tempo and beat phase are found: an
 * onset envelope (how much louder each 10 ms got, with the highs weighted so
 * hats and snares count), its autocorrelation across 70-180 bpm with a mild
 * pull toward common tempos, then the phase that lines a comb of beats up
 * with the most onsets. Each scene then lasts a whole number of bars and
 * starts on a bar line, counted from where the song is when recording starts.
 *
 * Anything that fails (no soundtrack, a decode error, no clear beat) leaves
 * the reel on its fixed lengths.
 */

import type { ReelScene } from './-year.video';

export interface BeatGrid {
  bpm: number;
  /** seconds into the analysed audio of the first beat */
  offset: number;
  /** 0..1: how clearly the beat stood out */
  confidence: number;
}

const HOP = 441; // 10 ms at 44.1 kHz
const MIN_BPM = 70;
const MAX_BPM = 180;

/** an onset strength per hop: positive change in (pre-emphasised) energy */
export function onsetEnvelope(
  samples: Float32Array,
  sampleRate: number,
): { env: Float32Array; hopS: number } {
  const hop = Math.max(1, Math.round((HOP * sampleRate) / 44_100));
  const frames = Math.floor(samples.length / hop);
  const energy = new Float32Array(frames);
  let prev = 0;
  for (let f = 0; f < frames; f++) {
    let sum = 0;
    const start = f * hop;
    for (let i = start; i < start + hop; i++) {
      // first difference: a cheap high-pass, so hats and snares count
      const x = samples[i] - prev * 0.97;
      prev = samples[i];
      sum += x * x;
    }
    energy[f] = Math.log1p(sum * 1000);
  }
  const env = new Float32Array(frames);
  for (let f = 1; f < frames; f++) env[f] = Math.max(0, energy[f] - energy[f - 1]);
  // take the slow loudness drift out: subtract a centred local mean (±200 ms)
  const out = new Float32Array(frames);
  const w = 20;
  const prefix = new Float64Array(frames + 1);
  for (let f = 0; f < frames; f++) prefix[f + 1] = prefix[f] + env[f];
  for (let f = 0; f < frames; f++) {
    const lo = Math.max(0, f - w);
    const hi = Math.min(frames, f + w + 1);
    out[f] = Math.max(0, env[f] - (prefix[hi] - prefix[lo]) / (hi - lo));
  }
  return { env: out, hopS: hop / sampleRate };
}

/** tempo and phase from an onset envelope, or null when there's no clear beat */
export function beatGrid(
  env: Float32Array,
  hopS: number,
  hintBpm?: number | null,
): BeatGrid | null {
  const n = env.length;
  const minLag = Math.floor(60 / MAX_BPM / hopS);
  const maxLag = Math.ceil(60 / MIN_BPM / hopS);
  if (n < maxLag * 4) return null;
  let mean = 0;
  for (let i = 0; i < n; i++) mean += env[i];
  mean /= n;
  let energy = 0;
  for (let i = 0; i < n; i++) energy += (env[i] - mean) ** 2;
  if (energy <= 1e-9) return null;
  if (hintBpm && hintBpm > 0) {
    // the file's own tagged tempo: right far more often than any guess here,
    // so only the phase is searched (half or double it to fit the range)
    let bpm = hintBpm;
    while (bpm < MIN_BPM) bpm *= 2;
    while (bpm > MAX_BPM) bpm /= 2;
    return phaseFit(env, 60 / bpm / hopS, hopS, 1);
  }
  let best = -Infinity;
  let bestLag = 0;
  const scores: number[] = [];
  const ac = (lag: number) => {
    let v = 0;
    for (let i = 0; i + lag < n; i++) v += (env[i] - mean) * (env[i + lag] - mean);
    return v / energy;
  };
  for (let lag = minLag; lag <= maxLag; lag++) {
    // a real beat lines up again two and four beats on; a 4:3 impostor doesn't
    const s = ac(lag) + 0.5 * ac(lag * 2) + 0.25 * ac(lag * 4);
    // a mild pull toward ~120 bpm, so a half or double tempo doesn't win on a tie
    const bpm = 60 / (lag * hopS);
    const prior = Math.exp(-0.5 * (Math.log2(bpm / 120) / 0.9) ** 2);
    const weighted = s * prior;
    scores.push(s);
    if (weighted > best) {
      best = weighted;
      bestLag = lag;
    }
  }
  const sorted = [...scores].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  const peak = Math.max(...scores);
  const confidence = Math.max(0, Math.min(1, (peak - median) * 4));
  if (confidence < 0.15) return null;
  // refine the lag between its neighbours (parabolic), for a steadier tempo
  const i0 = bestLag - minLag;
  let lag = bestLag;
  if (i0 > 0 && i0 < scores.length - 1) {
    const a = scores[i0 - 1];
    const b = scores[i0];
    const c = scores[i0 + 1];
    const d = a - 2 * b + c;
    if (d < 0) lag += (0.5 * (a - c)) / d;
  }
  return phaseFit(env, lag, hopS, confidence);
}

/** the phase for a beat period (in hops), fitted to the onsets */
function phaseFit(env: Float32Array, period: number, hopS: number, confidence: number): BeatGrid {
  const n = env.length;
  // the phase: the offset whose comb of beats lands on the most onset
  let bestPhase = 0;
  let bestSum = -Infinity;
  const steps = Math.max(1, Math.round(period));
  for (let p = 0; p < steps; p++) {
    let sum = 0;
    for (let t = p; t < n; t += period) sum += env[Math.round(t)] ?? 0;
    if (sum > bestSum) {
      bestSum = sum;
      bestPhase = p;
    }
  }
  // fit the grid to the real onsets: the strongest onset near each predicted
  // beat, then a straight line through them. a small tempo error would
  // otherwise drift the phase across the window
  const xs: number[] = [];
  const ys: number[] = [];
  const reach = Math.max(1, Math.floor(period / 4));
  for (let k = 0, t = bestPhase; t < n; k++, t = bestPhase + k * period) {
    const centre = Math.round(t);
    let at = -1;
    let peak = 0;
    for (let i = Math.max(0, centre - reach); i <= Math.min(n - 1, centre + reach); i++) {
      if (env[i] > peak) {
        peak = env[i];
        at = i;
      }
    }
    if (at >= 0) {
      xs.push(k);
      ys.push(at);
    }
  }
  let fitPeriod = period;
  let fitPhase = bestPhase;
  if (xs.length >= 8) {
    const mx = xs.reduce((a, b) => a + b, 0) / xs.length;
    const my = ys.reduce((a, b) => a + b, 0) / ys.length;
    let sxy = 0;
    let sxx = 0;
    for (let i = 0; i < xs.length; i++) {
      sxy += (xs[i] - mx) * (ys[i] - my);
      sxx += (xs[i] - mx) ** 2;
    }
    const slope = sxy / sxx;
    // trust the fit only when it agrees with the tempo it started from
    if (Math.abs(slope - period) / period < 0.03) {
      fitPeriod = slope;
      fitPhase = my - slope * mx;
    }
  }
  const offset = ((fitPhase % fitPeriod) + fitPeriod) % fitPeriod;
  return { bpm: 60 / (fitPeriod * hopS), offset: offset * hopS, confidence };
}

/**
 * the scenes re-timed onto bars. `startS` is where the song is (seconds into
 * the analysed audio's own timeline) when recording starts. each scene keeps
 * close to its own length, rounded to whole bars, and the first one ends on
 * the first bar line far enough in.
 */
export function onTheBeat(scenes: ReelScene[], grid: BeatGrid, startS: number): ReelScene[] {
  const beatMs = 60_000 / grid.bpm;
  // a bar of four; a slow song cuts every two beats instead
  const bar = beatMs * 4 > 2_400 ? beatMs * 2 : beatMs * 4;
  const startMs = startS * 1000;
  const firstBeatMs = grid.offset * 1000;
  // ms from recording start to the next bar line
  const sinceBar = (((startMs - firstBeatMs) % bar) + bar) % bar;
  const toBar = sinceBar === 0 ? 0 : bar - sinceBar;
  return scenes.map((scene, i) => {
    const bars = Math.max(1, Math.round(scene.ms / bar));
    if (i === 0) {
      // the first cut lands on a bar line near the scene's own length
      const bars0 = Math.max(0, Math.round((scene.ms - toBar) / bar));
      const ms = toBar + bars0 * bar;
      return { ...scene, ms: Math.round(ms < 1_200 ? ms + bar : ms) };
    }
    return { ...scene, ms: Math.round(bars * bar) };
  });
}

/** decode the soundtrack and find its beat (in the window around `fromS`), or null */
export async function soundtrackGrid(
  url: string,
  fromS: number,
  signal?: AbortSignal,
  hintBpm?: number | null,
): Promise<{ grid: BeatGrid; windowStartS: number } | null> {
  try {
    const res = await fetch(url, { credentials: 'same-origin', signal });
    if (!res.ok) return null;
    const bytes = await res.arrayBuffer();
    const Ctx =
      globalThis.OfflineAudioContext ??
      (globalThis as { webkitOfflineAudioContext?: typeof OfflineAudioContext })
        .webkitOfflineAudioContext;
    if (!Ctx) return null;
    const ctx = new Ctx(1, 44_100, 44_100);
    const audio = await ctx.decodeAudioData(bytes);
    const rate = audio.sampleRate;
    // 30 s from where the song is now (the chorus the story starts on)
    const windowStartS = Math.max(0, Math.min(fromS, audio.duration - 30));
    const from = Math.floor(windowStartS * rate);
    const to = Math.min(audio.length, from + 30 * rate);
    const mono = new Float32Array(to - from);
    for (let c = 0; c < audio.numberOfChannels; c++) {
      const data = audio.getChannelData(c);
      for (let i = from; i < to; i++) mono[i - from] += data[i] / audio.numberOfChannels;
    }
    const { env, hopS } = onsetEnvelope(mono, rate);
    const grid = beatGrid(env, hopS, hintBpm);
    return grid ? { grid, windowStartS } : null;
  } catch {
    return null;
  }
}
