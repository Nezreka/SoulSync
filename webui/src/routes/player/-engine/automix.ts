/**
 * Wave 2: AutoMix engine for the web player.
 * - Modes: 'off' (true gapless), 'smart_fades' (analysis cue points, skips silence/outros),
 *   'dj' (beat-matched ±6% max tempo ease, Camelot key aware, 8/16-beat phrase aligned).
 * - Album & concept-album detection keeps consecutive album tracks gapless with 0s fade.
 * - Web Audio sample-accurate scheduler for true gapless & smooth tempo-eased mixes.
 */

import { useSyncExternalStore } from 'react';

import { speakers } from '@/platform/audio-output';

import type { PlayItem } from './types';

import { getCrossfadeSeconds } from './crossfade';

export type AutoMixMode = 'off' | 'smart_fades' | 'dj';

export const AUTOMIX_MODES: readonly AutoMixMode[] = ['off', 'smart_fades', 'dj'] as const;

export const MAX_TEMPO_SHIFT = 0.06;
export const CONTINUOUS_SEGUE_SILENCE_S = 0.25;
const MIN_FADE_S = 1.5;
const DEFAULT_SMART_FADE_S = 4.0;

const KEY_MODE = 'ss-player:automix_mode';

export interface TrackAnalysis {
  track_id: number;
  duration_s: number;
  bpm: number | null;
  musical_key: string | null;
  camelot: string | null;
  peak_db: number | null;
  leading_silence_s: number;
  trailing_silence_s: number;
  mix_in_s: number;
  mix_out_s: number;
  waveform: number[];
}

export interface TransitionPlan {
  mode: AutoMixMode;
  kind: 'gapless' | 'gapless_album' | 'smart_fade' | 'dj_mix';
  mixOutSec: number;
  mixInSec: number;
  fadeSec: number;
  tempoRatio: number;
  tempoMatched: boolean;
  phraseBeats: number;
  camelotScore: number;
  fromBpm: number | null;
  toBpm: number | null;
  fromCamelot: string | null;
  toCamelot: string | null;
  reason: string;
}

const listeners = new Set<() => void>();
function emit() {
  for (const fn of listeners) fn();
}
function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getAutoMixMode(): AutoMixMode {
  try {
    const raw = localStorage.getItem(KEY_MODE);
    if (raw === 'off' || raw === 'smart_fades' || raw === 'dj') return raw;
    return getCrossfadeSeconds() > 0 ? 'smart_fades' : 'off';
  } catch {
    return 'off';
  }
}

export function setAutoMixMode(mode: AutoMixMode) {
  try {
    localStorage.setItem(KEY_MODE, mode);
  } catch {
    /* private mode */
  }
  emit();
}

export function cycleAutoMixMode(): AutoMixMode {
  const cur = getAutoMixMode();
  const next: AutoMixMode = cur === 'off' ? 'smart_fades' : cur === 'smart_fades' ? 'dj' : 'off';
  setAutoMixMode(next);
  return next;
}

export function useAutoMixMode(): AutoMixMode {
  return useSyncExternalStore(subscribe, getAutoMixMode, () => 'off');
}

export function autoMixModeLabel(mode: AutoMixMode): string {
  if (mode === 'off') return 'Off';
  // "DJ" is the one that picks songs (dj.ts)
  if (mode === 'dj') return 'Beat mix';
  return 'Smart Fades';
}

// ── Pure Harmonic / Beat / Album-Segue Rules (mirrors core/analysis/automix.py) ──

function parseCamelot(code: string | null | undefined): [number, 'A' | 'B'] | null {
  if (!code || code.length < 2) return null;
  const mode = code[code.length - 1].toUpperCase();
  if (mode !== 'A' && mode !== 'B') return null;
  const num = Number.parseInt(code.slice(0, -1), 10);
  if (!Number.isFinite(num) || num < 1 || num > 12) return null;
  return [num, mode];
}

export function camelotCompatible(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const pa = parseCamelot(a);
  const pb = parseCamelot(b);
  if (!pa || !pb) return 0;
  if (pa[0] === pb[0]) return 1;
  const dist = Math.min((pa[0] - pb[0] + 12) % 12, (pb[0] - pa[0] + 12) % 12);
  if (pa[1] === pb[1] && dist === 1) return 1;
  if (pa[1] === pb[1] && dist === 2) return 0.5;
  return 0;
}

/** Beat-match ratio for incoming track within ±6% max (supports half/double time). */
export function bestBpmRatio(
  fromBpm: number | null | undefined,
  toBpm: number | null | undefined,
  maxShift = MAX_TEMPO_SHIFT,
): { ratio: number; matched: boolean } {
  if (!fromBpm || !toBpm || fromBpm <= 0 || toBpm <= 0) {
    return { ratio: 1, matched: false };
  }
  let best = 1;
  let bestErr = 999;
  for (const mult of [1, 0.5, 2]) {
    const r = (fromBpm * mult) / toBpm;
    const err = Math.abs(r - 1);
    if (err < bestErr) {
      bestErr = err;
      best = r;
    }
  }
  if (bestErr <= maxShift + 1e-9) {
    const clamped = Math.max(1 - maxShift, Math.min(1 + maxShift, best));
    return { ratio: Math.round(clamped * 10000) / 10000, matched: true };
  }
  return { ratio: 1, matched: false };
}

/** Album and concept-album detection keeps consecutive album tracks gapless with no fade. */
export function isContinuousAlbumSegue(
  curr: PlayItem | null | undefined,
  next: PlayItem | null | undefined,
  currAnalysis?: TrackAnalysis | null,
  nextAnalysis?: TrackAnalysis | null,
): boolean {
  if (!curr || !next) return false;
  if (curr.type !== 'track' || next.type !== 'track') return false;
  if (!curr.parentId || !next.parentId || curr.parentId !== next.parentId) return false;

  if (curr.trackNumber != null && next.trackNumber != null) {
    const da = curr.discNumber ?? 1;
    const db = next.discNumber ?? 1;
    if (
      (da === db && next.trackNumber === curr.trackNumber + 1) ||
      (db === da + 1 && next.trackNumber === 1)
    ) {
      return true;
    }
  } else {
    return true;
  }

  if (
    currAnalysis &&
    nextAnalysis &&
    currAnalysis.trailing_silence_s <= CONTINUOUS_SEGUE_SILENCE_S &&
    nextAnalysis.leading_silence_s <= CONTINUOUS_SEGUE_SILENCE_S
  ) {
    return true;
  }
  return false;
}

export function computeTransitionPlan(
  curr: PlayItem | null | undefined,
  next: PlayItem | null | undefined,
  currAnalysis: TrackAnalysis | null | undefined,
  nextAnalysis: TrackAnalysis | null | undefined,
  mode: AutoMixMode = getAutoMixMode(),
  maxFadeSec = 12,
  fallbackDurationSec = 0,
): TransitionPlan | null {
  if (!curr || !next || curr.type !== 'track' || next.type !== 'track') return null;
  if (curr.id === next.id) return null;

  const currDur = currAnalysis?.duration_s || curr.duration || fallbackDurationSec || 0;
  const nextDur = nextAnalysis?.duration_s || next.duration || 0;
  const capFade = Math.max(MIN_FADE_S, Math.min(12, maxFadeSec || 12));
  const fromBpm = currAnalysis?.bpm ?? null;
  const toBpm = nextAnalysis?.bpm ?? null;
  const fromCamelot = currAnalysis?.camelot ?? null;
  const toCamelot = nextAnalysis?.camelot ?? null;
  const camelotScore = camelotCompatible(fromCamelot, toCamelot);

  if (mode === 'off') {
    return {
      mode: 'off',
      kind: 'gapless',
      mixOutSec: currDur,
      mixInSec: 0,
      fadeSec: 0,
      tempoRatio: 1,
      tempoMatched: false,
      phraseBeats: 0,
      camelotScore,
      fromBpm,
      toBpm,
      fromCamelot,
      toCamelot,
      reason: 'gapless',
    };
  }

  if (isContinuousAlbumSegue(curr, next, currAnalysis, nextAnalysis)) {
    return {
      mode,
      kind: 'gapless_album',
      mixOutSec: currDur,
      mixInSec: 0,
      fadeSec: 0,
      tempoRatio: 1,
      tempoMatched: false,
      phraseBeats: 0,
      camelotScore,
      fromBpm,
      toBpm,
      fromCamelot,
      toCamelot,
      reason: 'album_segue',
    };
  }

  const leadSil = Math.max(0, nextAnalysis?.leading_silence_s ?? 0);
  const trailSil = Math.max(0, currAnalysis?.trailing_silence_s ?? 0);
  const rawMixIn = nextAnalysis?.mix_in_s || leadSil || 0;
  const usableEnd = currDur > 0 ? Math.max(0, currDur - trailSil) : 0;
  const rawMixOut = currAnalysis?.mix_out_s || usableEnd;

  const mixInSec =
    nextDur > 0
      ? Math.max(0, Math.min(rawMixIn, nextDur * 0.25))
      : Math.max(0, Math.min(rawMixIn, 15));
  const mixOutAnchor =
    currDur > 0 ? Math.max(currDur * 0.65, Math.min(usableEnd, rawMixOut || usableEnd)) : 0;

  let durLimit = capFade;
  if (currDur > 0) durLimit = Math.min(durLimit, currDur * 0.3);
  if (nextDur > 0) durLimit = Math.min(durLimit, nextDur * 0.3);

  if (durLimit < MIN_FADE_S || currDur <= MIN_FADE_S + 2) {
    return {
      mode,
      kind: 'gapless',
      mixOutSec: usableEnd || currDur,
      mixInSec: leadSil,
      fadeSec: 0,
      tempoRatio: 1,
      tempoMatched: false,
      phraseBeats: 0,
      camelotScore,
      fromBpm,
      toBpm,
      fromCamelot,
      toCamelot,
      reason: 'track_too_short',
    };
  }

  if (mode === 'dj' && fromBpm && fromBpm > 0) {
    const { ratio, matched } = bestBpmRatio(fromBpm, toBpm, MAX_TEMPO_SHIFT);
    const beatSec = 60 / fromBpm;
    let beats = camelotScore >= 0.5 && 16 * beatSec <= durLimit ? 16 : 8;
    let phraseSec = beats * beatSec;
    if (phraseSec > durLimit) {
      beats = 8;
      phraseSec = Math.min(durLimit, 8 * beatSec);
    }
    const fadeSec = Math.max(MIN_FADE_S, Math.min(durLimit, phraseSec));
    const rawStart = Math.max(0, mixOutAnchor - fadeSec);
    const snappedBeats = Math.max(0, Math.round(rawStart / beatSec));
    const mixOutSec = Math.min(Math.max(0, currDur - fadeSec), snappedBeats * beatSec);
    return {
      mode: 'dj',
      kind: 'dj_mix',
      mixOutSec: Math.round(mixOutSec * 1000) / 1000,
      mixInSec: Math.round(mixInSec * 1000) / 1000,
      fadeSec: Math.round(fadeSec * 1000) / 1000,
      tempoRatio: ratio,
      tempoMatched: matched,
      phraseBeats: beats,
      camelotScore,
      fromBpm,
      toBpm,
      fromCamelot,
      toCamelot,
      reason: matched ? 'dj_beat_match' : 'dj_phrase_blend',
    };
  }

  const outroTail = Math.max(0, usableEnd - mixOutAnchor);
  const fadeSec = Math.max(
    MIN_FADE_S,
    Math.min(durLimit, Math.max(DEFAULT_SMART_FADE_S, outroTail)),
  );
  const mixOutSec = Math.max(0, usableEnd - fadeSec);
  return {
    mode,
    kind: 'smart_fade',
    mixOutSec: Math.round(mixOutSec * 1000) / 1000,
    mixInSec: Math.round(mixInSec * 1000) / 1000,
    fadeSec: Math.round(fadeSec * 1000) / 1000,
    tempoRatio: 1,
    tempoMatched: false,
    phraseBeats: 0,
    camelotScore,
    fromBpm,
    toBpm,
    fromCamelot,
    toCamelot,
    reason: 'smart_fade',
  };
}

export function formatMixLabel(plan: TransitionPlan | null | undefined): string | null {
  if (!plan) return null;
  if (plan.kind === 'gapless_album') return 'Gapless album segue';
  if (plan.kind === 'gapless') return 'Gapless transition';
  if (plan.kind === 'dj_mix') {
    const bits: string[] = [`DJ mix`, `${plan.phraseBeats} beats`];
    if (plan.fromBpm) bits.push(`${Math.round(plan.fromBpm)} BPM`);
    if (plan.fromCamelot && plan.toCamelot) bits.push(`${plan.fromCamelot} → ${plan.toCamelot}`);
    return bits.join(' · ');
  }
  return `Smart Fade · ${Math.round(plan.fadeSec)}s`;
}

// ── Web Audio Sample-Accurate Gapless & Tempo-Eased Scheduler ────────────────

const MAX_DECODED_BUFFERS = 2;
/** a song's opening is all a bridge needs: this much of the file (bytes), more
 *  when that wasn't enough (a big cover sits in front of the sound), then the
 *  whole of it, if it isn't too big to have in memory decoded */
const OPENINGS = [4, 16].map((mb) => mb * 1024 * 1024);
const MAX_DECODE_BYTES = 25 * 1024 * 1024;
/** an opening shorter than this (s) is no use */
const OPENING = 3;
const decodedBuffers = new Map<string, AudioBuffer>();
const decoding = new Map<string, Promise<AudioBuffer | null>>();

/** the opening of a song fetched ahead, decoded. a whole song decoded is over
 *  a hundred megabytes, and one of 25 MB as a file never got a bridge at all */
export async function decodeOpening(
  ctx: AudioContext,
  trackId: string,
  blob: Blob,
): Promise<AudioBuffer | null> {
  const existing = decodedBuffers.get(trackId);
  if (existing) return existing;
  const under = decoding.get(trackId);
  if (under) return under;
  const work = opening(ctx, blob).then((buf) => {
    decoding.delete(trackId);
    if (!buf) return null;
    decodedBuffers.set(trackId, buf);
    if (decodedBuffers.size > MAX_DECODED_BUFFERS) {
      const oldest = decodedBuffers.keys().next().value;
      if (oldest !== undefined) decodedBuffers.delete(oldest);
    }
    return buf;
  });
  decoding.set(trackId, work);
  return work;
}

async function opening(ctx: AudioContext, blob: Blob): Promise<AudioBuffer | null> {
  const part = async (bytes: number) => {
    try {
      return await ctx.decodeAudioData(await blob.slice(0, bytes).arrayBuffer());
    } catch {
      return null; // a kind of file that can't be read without its end
    }
  };
  for (const bytes of OPENINGS) {
    if (blob.size <= bytes) break;
    const buf = await part(bytes);
    if (buf && buf.duration >= OPENING) return buf;
  }
  return blob.size <= MAX_DECODE_BYTES ? part(blob.size) : null;
}

export interface ScheduledHandoff {
  cancel: () => void;
  startTime: number;
  /** where in the song it is now (s) */
  at: () => number;
  setGain: (linear: number) => void;
  fadeOut: (seconds: number) => void;
}

/**
 * Sample-accurate Web Audio scheduling for the incoming track's first segment
 * (true 0ms gapless bridge while the HTMLAudioElement catches up, or smooth
 * equal-power sine fade-in with DJ tempo ease).
 */
export function scheduleWebAudioBridge(
  ctx: AudioContext,
  buffer: AudioBuffer,
  opts: {
    delaySec: number;
    offsetSec: number;
    fadeSec: number;
    targetGain: number;
    tempoRatio?: number;
    bridgeDurationSec?: number;
    /** where the song's own sound goes in (its equalizer); absent: the speakers */
    into?: AudioNode | null;
    /** it takes over from the same sound (s): in as that goes out, in a line */
    slipSec?: number;
    /** when exactly it begins, on the context's clock, in place of delaySec */
    startAt?: number;
  },
): ScheduledHandoff {
  const now = ctx.currentTime;
  const startAt = opts.startAt ?? now + Math.max(0, opts.delaySec);
  const src = ctx.createBufferSource();
  src.buffer = buffer;

  const gain = ctx.createGain();
  const vol = Math.max(0, Math.min(2, opts.targetGain));
  const fade = Math.max(0, opts.fadeSec);
  const ratio = Math.max(1 - MAX_TEMPO_SHIFT, Math.min(1 + MAX_TEMPO_SHIFT, opts.tempoRatio ?? 1));

  if (opts.slipSec) {
    gain.gain.value = 0;
    gain.gain.setValueAtTime(0, startAt);
    gain.gain.linearRampToValueAtTime(vol, startAt + opts.slipSec);
  } else if (fade > 0.05) {
    const steps = 32;
    const curve = new Float32Array(steps);
    for (let i = 0; i < steps; i++) {
      curve[i] = Math.sin(((i / (steps - 1)) * Math.PI) / 2) * vol;
    }
    gain.gain.setValueAtTime(0, startAt);
    gain.gain.setValueCurveAtTime(curve, startAt, fade);
  } else {
    gain.gain.setValueAtTime(vol, startAt);
  }

  if (Math.abs(ratio - 1) > 0.001 && fade > 0.1) {
    src.playbackRate.setValueAtTime(ratio, startAt);
    src.playbackRate.linearRampToValueAtTime(1, startAt + fade);
  }

  src.connect(gain).connect(opts.into ?? speakers(ctx));
  const playDur = opts.bridgeDurationSec
    ? Math.min(buffer.duration - opts.offsetSec, opts.bridgeDurationSec)
    : undefined;
  src.start(startAt, Math.max(0, opts.offsetSec), playDur && playDur > 0 ? playDur : undefined);

  let stopped = false;
  return {
    startTime: startAt,
    at: () => Math.max(0, opts.offsetSec) + Math.max(0, ctx.currentTime - startAt),
    setGain: (linear) => {
      if (!stopped) gain.gain.setTargetAtTime(Math.max(0, linear), ctx.currentTime, 0.004);
    },
    fadeOut: (seconds) => {
      const now = ctx.currentTime;
      const from = gain.gain.value;
      gain.gain.cancelScheduledValues(now);
      gain.gain.setValueAtTime(from, now);
      gain.gain.linearRampToValueAtTime(0, now + seconds);
    },
    cancel: () => {
      if (stopped) return;
      stopped = true;
      try {
        src.stop();
        src.disconnect();
        gain.disconnect();
      } catch {
        /* already finished */
      }
    },
  };
}
