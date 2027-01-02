/**
 * a film's sound: the same numbers as the server's converter, the way through
 * the browser's sound nodes, and which of the two does what.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  AS_IT_IS,
  DEEP,
  EVEN,
  evenLevelDb,
  filmSoundFrom,
  HOME,
  KNEE_DB,
  madeByServer,
  ownMakeup,
  SHARE,
  SPEECH,
  wireFilmSound,
} from './filmsound';

describe('the numbers', () => {
  const server = readFileSync(
    resolve(__dirname, '../../../../../core/player/film_sound.py'),
    'utf8',
  );
  const said = (pattern: RegExp) => pattern.exec(server)?.slice(1).map(Number);

  it('are the ones the converter uses', () => {
    expect(said(/^HOME = (.+)$/m)).toEqual([HOME]);
    for (const even of ['on', 'night'] as const) {
      const line = new RegExp(
        `"${even}": \\{"from": (.+?), "ratio": (.+?), "attack": (.+?), "release": (.+?), "up": (.+?)\\}`,
      );
      const { from, ratio, attack, release, up } = EVEN[even];
      expect(said(line)).toEqual([from, ratio, attack * 1000, release * 1000, up]);
    }
    expect(said(/^SHARE = (.+)$/m)).toEqual([SHARE]);
    expect(said(/^SPEECH = \((.+), (.+)\)$/m)).toEqual([SPEECH.hz, SPEECH.db]);
    expect(said(/^DEEP = \((.+), (.+)\)$/m)).toEqual([DEEP.hz, DEEP.db]);
    // ffmpeg says its knee as a factor over both sides
    const [knee] = said(/^KNEE = (.+)$/m) ?? [];
    expect(20 * Math.log10(Math.sqrt(knee))).toBeCloseTo(KNEE_DB, 1);
  });

  it('bring a film to where they expect it, and never far up', () => {
    const loud = (integrated_lufs: number, audio_stream = 0) => ({
      integrated_lufs,
      audio_stream,
      true_peak_db: null,
    });
    expect(evenLevelDb(loud(-16))).toBe(-8);
    expect(evenLevelDb(loud(-28.5))).toBe(4.5);
    expect(evenLevelDb(loud(-45))).toBe(10);
    expect(evenLevelDb(null)).toBe(0);
    expect(evenLevelDb(loud(Number.NaN))).toBe(0);
    // commentary isn't as loud as the film's own track
    expect(evenLevelDb(loud(-16), 1)).toBe(0);
    expect(evenLevelDb(loud(-16, 1), 1)).toBe(-8);
  });
});

describe("the browser's own makeup", () => {
  it('follows the web audio formula where it can be worked out by hand', () => {
    // no knee: full scale comes out at from * (1 - 1/ratio), and 60 % of that is given back
    expect(ownMakeup(-3, 0, 20)).toBeCloseTo(0.6 * 3 * (1 - 1 / 20), 3);
    expect(ownMakeup(-40, 0, 5)).toBeCloseTo(0.6 * 40 * 0.8, 3);
    // what chrome's own defaults give (threshold -24, knee 30, ratio 12)
    const soft = ownMakeup(-43, 18, 3);
    expect(soft).toBeGreaterThan(0.6 * 25 * (2 / 3));
    expect(soft).toBeLessThan(0.6 * 43 * (2 / 3));
  });
});

/** sound nodes that only remember what they're joined to */
function paper() {
  const made: Node[] = [];
  class Node {
    to: Node[] = [];
    [key: string]: unknown;
    constructor(readonly kind: string) {
      made.push(this);
      for (const p of ['gain', 'threshold', 'knee', 'ratio', 'attack', 'release', 'frequency', 'Q'])
        this[p] = { value: 0 };
    }
    connect(next: Node) {
      this.to.push(next);
      return next;
    }
    disconnect(next: Node) {
      if (!this.to.includes(next)) throw new Error('not connected');
      this.to = this.to.filter((n) => n !== next);
    }
  }
  const ctx = {
    createGain: () => new Node('gain'),
    createDynamicsCompressor: () => new Node('hold'),
    createBiquadFilter: () => new Node('band'),
    createChannelSplitter: () => new Node('split'),
    createChannelMerger: () => new Node('merge'),
  } as unknown as BaseAudioContext;
  const from = new Node('from');
  const to = new Node('to');
  from.connect(to);
  const way = (n: Node = from, seen: string[] = []): string[] =>
    n === to ? seen : way(n.to[0], [...seen, n.kind]);
  const wire = (sound: Parameters<typeof wireFilmSound>[3]) =>
    wireFilmSound(ctx, from as unknown as AudioNode, to as unknown as AudioNode, sound);
  return { from, to, made, way, wire };
}

describe('the way through the sound nodes', () => {
  it('is a plain wire when nothing is asked for', () => {
    const { way, wire, made } = paper();
    wire(AS_IT_IS);
    expect(way()).toEqual(['from']);
    expect(made).toHaveLength(2);
  });

  it('goes voices first, then the rules, and a limiter at the end', () => {
    const { way, wire, from } = paper();
    const off = wire({ even: 'night', voices: true });
    expect(way()).toEqual('from gain split gain merge band band hold gain hold gain'.split(' '));
    off();
    expect(way()).toEqual(['from']);
    expect(from.to).toHaveLength(1);
    wire({ even: 'on', voices: false });
    expect(way()).toEqual(['from', 'gain', 'hold', 'gain', 'hold', 'gain']);
  });

  it("takes the browser's own makeup out again", () => {
    const { wire, made } = paper();
    wire({ even: 'on', voices: false });
    const at = made.findIndex((n) => n.kind === 'hold');
    const value = (n: number, key: string) => (made[n][key] as { value: number }).value;
    expect([value(at, 'threshold'), value(at, 'knee'), value(at, 'ratio')]).toEqual([-43, 18, 3]);
    expect(20 * Math.log10(value(at + 1, 'gain'))).toBeCloseTo(10 - ownMakeup(-43, 18, 3), 5);
  });
});

it('reads what the converter already did off its address', () => {
  expect(madeByServer('/api/player/transcode/movie/5?q=original&even=night&voices=1')).toEqual({
    even: 'night',
    voices: true,
  });
  expect(madeByServer('/api/player/stream/movie/5')).toEqual(AS_IT_IS);
  expect(madeByServer('/x?even=loud&voices=surround')).toEqual(AS_IT_IS);
  expect(madeByServer(undefined)).toEqual(AS_IT_IS);
});

it('is off until somebody picks it, and after junk', () => {
  expect(filmSoundFrom(null, null)).toEqual(AS_IT_IS);
  expect(filmSoundFrom('on', '1')).toEqual({ even: 'on', voices: true });
  expect(filmSoundFrom('loud', 'yes')).toEqual(AS_IT_IS);
});
