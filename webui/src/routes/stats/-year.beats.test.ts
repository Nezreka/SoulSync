import { describe, expect, it } from 'vitest';

import type { ReelScene } from './-year.video';

import { beatGrid, onTheBeat, onsetEnvelope } from './-year.beats';

const RATE = 22_050;

/** a drum-ish click track: a short noisy burst on every beat, a quieter one between */
function clicks(bpm: number, seconds: number, offsetS: number, seed = 1): Float32Array {
  const out = new Float32Array(Math.floor(seconds * RATE));
  let r = seed;
  const noise = () => {
    r = (r * 16807) % 2147483647;
    return (r / 2147483647) * 2 - 1;
  };
  for (let i = 0; i < out.length; i++) out[i] = noise() * 0.01;
  const beat = 60 / bpm;
  for (let t = offsetS; t < seconds; t += beat) {
    const start = Math.floor(t * RATE);
    for (let i = 0; i < 0.03 * RATE && start + i < out.length; i++) {
      out[start + i] += noise() * Math.exp(-i / (0.006 * RATE));
    }
    const off = Math.floor((t + beat / 2) * RATE);
    for (let i = 0; i < 0.02 * RATE && off + i < out.length; i++) {
      out[off + i] += noise() * 0.3 * Math.exp(-i / (0.004 * RATE));
    }
  }
  return out;
}

const grid = (bpm: number, offset: number) => {
  const { env, hopS } = onsetEnvelope(clicks(bpm, 30, offset), RATE);
  return beatGrid(env, hopS);
};

describe('finding the beat', () => {
  it.each([96, 120, 128, 150])('finds %s bpm and where the beats fall', (bpm) => {
    const g = grid(bpm, 0.37)!;
    expect(g).not.toBeNull();
    expect(Math.abs(g.bpm - bpm)).toBeLessThan(1.5);
    const beat = 60 / bpm;
    // the phase lands on a beat (within 25 ms), not between them
    const err = Math.abs(((((g.offset - 0.37) % beat) + beat + beat / 2) % beat) - beat / 2);
    expect(err).toBeLessThan(0.025);
  });

  it("takes the file's tagged tempo and finds only the phase", () => {
    const { env, hopS } = onsetEnvelope(clicks(96, 30, 0.37), RATE);
    // a tag of 48 (half time) fits the range as 96
    const g = beatGrid(env, hopS, 48)!;
    expect(Math.abs(g.bpm - 96)).toBeLessThan(1);
    const beat = 60 / 96;
    const err = Math.abs(((((g.offset - 0.37) % beat) + beat + beat / 2) % beat) - beat / 2);
    expect(err).toBeLessThan(0.025);
  });

  it('says no beat when there is none', () => {
    const quiet = new Float32Array(30 * RATE);
    const { env, hopS } = onsetEnvelope(quiet, RATE);
    expect(beatGrid(env, hopS)).toBeNull();
  });
});

describe('scenes on the beat', () => {
  const scenes: ReelScene[] = [
    { kind: 'intro', kicker: '', title: '', ms: 2_800 },
    { kind: 'minutes', kicker: '', title: '', ms: 2_800 },
    { kind: 'card', kicker: '', title: '', ms: 4_000 },
  ] as ReelScene[];

  it('each cut lands on a bar line counted from the song', () => {
    const g = { bpm: 120, offset: 0.25, confidence: 1 }; // a bar is 2 s
    const startS = 10.8; // 0.55 s into a bar: the next bar line is 1.45 s away
    const out = onTheBeat(scenes, g, startS);
    expect(out.map((s) => s.ms)).toEqual([3_450, 2_000, 4_000]);
    let t = startS * 1000;
    for (const s of out.slice(0, -1)) {
      t += s.ms;
      expect((((t - 250) % 2_000) + 2_000) % 2_000).toBeCloseTo(0, 5);
    }
  });

  it('a slow song cuts every two beats', () => {
    const out = onTheBeat(scenes, { bpm: 70, offset: 0, confidence: 1 }, 0);
    const twoBeats = (60_000 / 70) * 2;
    expect(out[1].ms).toBe(Math.round(Math.round(2_800 / twoBeats) * twoBeats));
  });

  it('the first scene is never cut to a flash', () => {
    // 0.1 s before a bar line
    const out = onTheBeat(scenes, { bpm: 120, offset: 0, confidence: 1 }, 1.9);
    expect(out[0].ms).toBeGreaterThanOrEqual(1_200);
  });
});
