/**
 * dj mode: one song goes over into the next on the beat. the server makes the
 * sound between the two (core/analysis/blend.py): it begins as the first song
 * and ends as the second, sample for sample, so the player slips into it while
 * the first still plays, and out of it once only the second is left.
 */
import type { TransitionPlan } from './automix';

/** what the server says of it. seconds into the piece, but for ``out_s`` and ``in_s`` */
export interface BlendInfo {
  kind: 'beat' | 'fade';
  /** where in the first song it begins, and in the second it ends */
  out_s: number;
  in_s: number;
  /** only the first song until here */
  lead_s: number;
  /** both are heard for this long after that */
  over_s: number;
  /** only the second from here on, as it is in its file */
  own_s: number;
  seconds: number;
  beats: number;
  /** how fast the second song goes while both play (1: its own tempo) */
  tempo: number;
}

export interface Blend {
  info: BlendInfo;
  sound: AudioBuffer;
}

/** songs are asked for this long (s) before the first one ends */
export const BLEND_AHEAD = 90;
/** the most seconds two songs overlap: dj mode counts in beats, 8 or 16 */
export const BLEND_LONGEST = 12;
/** a player slips in from this long (s) after its start, so there's something to go by */
export const SLIP_FROM = 0.3;
/** this long after now (s), so it's laid before it's heard */
export const SLIP_AHEAD = 0.05;
/** and the change from one to the other, which are the same there (s) */
export const SLIP = 0.03;

/** ``at`` seconds into the first song: only that one is heard, in both */
export function canSlipIn({ out_s, lead_s }: BlendInfo, at: number): boolean {
  return at >= out_s + SLIP_FROM && at <= out_s + lead_s - SLIP_AHEAD - SLIP - 0.1;
}

/** where in the first song the second one is the one playing */
export function turnsAt({ out_s, lead_s, over_s }: BlendInfo): number {
  return out_s + lead_s + over_s / 2;
}

/** where the second song is, ``at`` seconds into the piece: at the first one's
 *  tempo while both play, then easing back to its own */
export function placeInNext(info: BlendInfo, at: number): number {
  const { lead_s, over_s, own_s, tempo } = info;
  const alone = lead_s + over_s;
  const from = shiftOf(info) + own_s; // here it's as it is in its file
  if (at >= own_s) return from + at - own_s;
  const eased = own_s - alone;
  const start = from - (eased * (1 + tempo)) / 2;
  if (at < alone) return Math.max(0, start - (alone - at) * tempo);
  const left = 1 - (at - alone) / eased;
  // the tempo goes from the first one's to its own evenly
  return from - (own_s - at) * (1 + ((tempo - 1) * left) / 2);
}

/** the second song's clock less the piece's, once it's alone */
export function shiftOf({ in_s, seconds }: BlendInfo): number {
  return in_s - seconds;
}

/** the plan for the seek bar and the line under the song, as it'll really go */
export function planWith(plan: TransitionPlan, info: BlendInfo): TransitionPlan {
  const beat = info.kind === 'beat';
  return {
    ...plan,
    kind: beat ? 'dj_mix' : 'smart_fade',
    mixOutSec: info.out_s + info.lead_s,
    mixInSec: Math.max(0, placeInNext(info, info.lead_s)),
    fadeSec: info.over_s,
    tempoRatio: info.tempo,
    tempoMatched: beat,
    phraseBeats: info.beats,
    reason: beat ? 'dj_beat_match' : 'dj_fade',
  };
}
