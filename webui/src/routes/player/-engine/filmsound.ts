/**
 * a film's sound for a living room: loud scenes held down ("even sound"),
 * voices brought up ("clear voices"). it works on the sound as it comes, so on
 * live tv and the breaks in a guide channel too.
 *
 * the same numbers as core/player/film_sound.py on the server, which makes it
 * for players that can't, and FilmSound.kt in the app: keep them equal (the
 * test reads the server's).
 */

import { dbToLinear, VIDEO_MAX_BOOST_DB, type VideoLoudness } from './loudness';

export type Even = 'off' | 'on' | 'night';

export interface FilmSound {
  even: Even;
  voices: boolean;
}

export const AS_IT_IS: FilmSound = { even: 'off', voices: false };

/** as it was kept on this screen; junk is off */
export function filmSoundFrom(even: string | null, voices: string | null): FilmSound {
  return { even: even === 'on' || even === 'night' ? even : 'off', voices: voices === '1' };
}

/** what the rules expect a film to measure (LUFS) */
export const HOME = -24;
/** where sound begins to be held down, how hard, how soon (s), and what everything goes up by */
export const EVEN = {
  on: { from: -34, ratio: 3, attack: 0.02, release: 0.4, up: 10 },
  night: { from: -40, ratio: 5, attack: 0.01, release: 0.5, up: 12 },
} as const;
/** how far to each side of ``from`` the corner is soft (dB) */
export const KNEE_DB = 9;
/** the last one in the row: nothing gets past full scale */
const LIMIT = { from: -3, ratio: 20, attack: 0.002, release: 0.1 };
/** stereo voices: how much of the other side each side takes, and two bands (Hz, dB) */
export const SHARE = 0.3;
export const SPEECH = { hz: 2200, db: 4 };
export const DEEP = { hz: 180, db: -6 };
/** two octaves wide, as the filter wants it */
const SPEECH_Q = 2 / 3;

/** the dB an evened film is moved by first, so the rules meet it where they expect it */
export function evenLevelDb(loud: VideoLoudness | null | undefined, audioTrack = 0): number {
  const lufs = loud?.integrated_lufs;
  if (typeof lufs !== 'number' || !Number.isFinite(lufs)) return 0;
  // another audio track (a dub, commentary) wasn't measured
  if ((loud?.audio_stream ?? 0) !== audioTrack) return 0;
  return Math.round(Math.max(-24, Math.min(VIDEO_MAX_BOOST_DB, HOME - lufs)) * 100) / 100 + 0;
}

/** what the converter already did to the sound at this address */
export function madeByServer(url: string | undefined): FilmSound {
  const query = new URLSearchParams(url?.split('?')[1] ?? '');
  const even = query.get('even');
  return {
    even: even === 'on' || even === 'night' ? even : 'off',
    voices: query.get('voices') === '1',
  };
}

const toDb = (x: number) => 20 * Math.log10(x);

/**
 * a browser's compressor turns everything up by itself, and there's no switch
 * for it. how much (dB) is a formula in the web audio standard: taken out
 * again, only ``up`` is left
 */
export function ownMakeup(from: number, knee: number, ratio: number): number {
  const start = dbToLinear(from);
  const bent = (x: number, k: number) =>
    x < start ? x : start + (1 - Math.exp(-k * (x - start))) / k;
  const slope = (x: number, k: number) => toDb(bent(x * 1.001, k) / bent(x, k)) / toDb(1.001);
  let low = 0.1;
  let high = 10_000;
  let k = 5;
  for (let i = 0; i < 15; i++) {
    if (slope(dbToLinear(from + knee), k) < 1 / ratio) high = k;
    else low = k;
    k = Math.sqrt(low * high);
  }
  const atEnd = knee > 0 ? toDb(bent(dbToLinear(from + knee), k)) : from;
  return -0.6 * (atEnd + (0 - from - knee) / ratio);
}

function held(
  ctx: BaseAudioContext,
  rule: { from: number; ratio: number; attack: number; release: number },
  knee: number,
  up: number,
): [AudioNode, AudioNode] {
  const c = ctx.createDynamicsCompressor();
  c.threshold.value = rule.from - knee / 2;
  c.knee.value = knee;
  c.ratio.value = rule.ratio;
  c.attack.value = rule.attack;
  c.release.value = rule.release;
  const g = ctx.createGain();
  g.gain.value = dbToLinear(up - ownMakeup(rule.from - knee / 2, knee, rule.ratio));
  c.connect(g);
  return [c, g];
}

/** stereo has no speaker for voices: what both sides share goes up, and the rumble down */
function clearer(ctx: BaseAudioContext): [AudioNode, AudioNode] {
  const split = ctx.createChannelSplitter(2);
  const merge = ctx.createChannelMerger(2);
  for (const from of [0, 1]) {
    for (const to of [0, 1]) {
      const g = ctx.createGain();
      g.gain.value = from === to ? 1 - SHARE : SHARE;
      split.connect(g, from);
      g.connect(merge, 0, to);
    }
  }
  const speech = ctx.createBiquadFilter();
  speech.type = 'peaking';
  speech.frequency.value = SPEECH.hz;
  speech.Q.value = SPEECH_Q;
  speech.gain.value = SPEECH.db;
  const deep = ctx.createBiquadFilter();
  deep.type = 'lowshelf';
  deep.frequency.value = DEEP.hz;
  deep.gain.value = DEEP.db;
  merge.connect(speech).connect(deep);
  return [split, deep];
}

/**
 * the way from ``from`` to ``to`` through what's asked for. returns what takes it
 * down again; asked for nothing it's a plain wire, so every speaker stays as it is
 */
export function wireFilmSound(
  ctx: BaseAudioContext,
  from: AudioNode,
  to: AudioNode,
  sound: FilmSound,
): () => void {
  from.disconnect(to);
  if (sound.even === 'off' && !sound.voices) {
    from.connect(to);
    return () => undefined;
  }
  // a browser's compressor has two channels: put surround on two speakers the
  // usual way first, and a mono film on both
  const two = ctx.createGain();
  two.channelCount = 2;
  two.channelCountMode = 'explicit';
  two.channelInterpretation = 'speakers';
  const row: [AudioNode, AudioNode][] = [[two, two]];
  if (sound.voices) row.push(clearer(ctx));
  if (sound.even !== 'off') {
    row.push(held(ctx, EVEN[sound.even], 2 * KNEE_DB, EVEN[sound.even].up));
  }
  row.push(held(ctx, LIMIT, 0, 0));
  row.forEach(([into], i) => (i ? row[i - 1][1] : from).connect(into));
  const last = row[row.length - 1][1];
  last.connect(to);
  return () => {
    from.disconnect(two);
    last.disconnect(to);
    from.connect(to);
  };
}
