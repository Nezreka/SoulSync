import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { dockEqualizer } from '../features/equalizer/dock';
import {
  dbToLinear,
  inAlbumContext,
  levelPrefsFrom,
  songLevelDb,
} from '../routes/player/-engine/loudness';
import { loadDock, row, settle } from './dock-player';

/**
 * volume levelling in the dock: the gains the server measured, by /player's own
 * rules, on a gain of its own in the web audio chain. the compressor that stood in
 * for it is a setting of its own.
 */

const gains = (track: number, album: number | null = null) => ({
  track_gain: track,
  track_peak: 0.2,
  album_gain: album,
  album_peak: album === null ? null : 0.2,
  reference_lufs: -18,
});

const chain: FakeNode[] = [];
class FakeNode {
  to: unknown[] = [];
  gain = this.param(1);
  threshold = this.param(0);
  ratio = this.param(1);
  attack = this.param(0);
  release = this.param(0);
  frequency = this.param(0);
  Q = this.param(0);
  constructor(
    public context: unknown,
    public kind: string,
    public source?: HTMLMediaElement,
  ) {
    chain.push(this);
  }
  /** set and glided to alike: where it ends up */
  param(value: number) {
    const p = {
      value,
      cancelScheduledValues: () => undefined,
      setValueAtTime: (v: number) => void (p.value = v),
      setTargetAtTime: (v: number) => void (p.value = v),
    };
    return p;
  }
  connect(x: unknown) {
    this.to.push(x);
  }
  disconnect() {
    this.to = [];
  }
}
class FakeContext {
  state = 'running';
  currentTime = 0;
  destination = { kind: 'speakers' };
  createGain = () => new FakeNode(this, 'gain');
  createAnalyser = () => new FakeNode(this, 'analyser');
  createBiquadFilter = () => new FakeNode(this, 'band');
  createDynamicsCompressor = () => new FakeNode(this, 'compressor');
  createMediaElementSource = (el: HTMLMediaElement) => new FakeNode(this, 'source', el);
}

const server = {
  tracks: {} as Record<string, unknown>,
  settings: {} as Record<string, unknown>,
};
const answer = (url: string) => {
  if (url.startsWith('/api/player/loudness')) return { success: true, tracks: server.tracks };
  if (url === '/api/player/settings') return { settings: server.settings };
  return undefined;
};
const SONGS = [
  { ...row({ title: 'loud', id: 1 }), lib2_album_id: 5, track_number: 1 },
  { ...row({ title: 'quiet', id: 2 }), lib2_album_id: 5, track_number: 2 },
  { ...row({ title: 'new', id: 3 }), lib2_album_id: 8, track_number: 1 },
];

async function playing(songs = SONGS) {
  const dock = loadDock(answer);
  dock.run('npInitVisualizer = initVisualizerForReal; npv2Init()');
  dock.run('npv2SetNormalize(true)');
  await dock.run('playTrackList')(songs, 'Test');
  await settle();
  const db = () => 20 * Math.log10(dock.run('NPV2.eq.level.gain.value') as number);
  return { dock, db };
}

beforeEach(() => {
  localStorage.clear();
  chain.length = 0;
  server.tracks = { 1: gains(-9), 2: gains(4), 3: null };
  server.settings = { loudness_mode: 'track' };
  vi.stubGlobal('AudioContext', FakeContext);
  window.SoulSyncLevelling = { dbToLinear, inAlbumContext, levelPrefsFrom, songLevelDb };
  window.SoulSyncEqualizer = dockEqualizer;
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete window.SoulSyncLevelling;
  delete window.SoulSyncEqualizer;
});

describe('volume levelling in the dock', () => {
  it('plays each song at its measured gain, louder and quieter, and one not measured a little down', async () => {
    const { dock, db } = await playing();
    expect(db()).toBeCloseTo(-9, 5);
    // on the way out of the player: source, level, equalizer
    const main = chain.find((n) => n.source?.id === 'audio-player')!;
    expect(main.to).toEqual([dock.run('NPV2.eq.level')]);
    expect(dock.run('NPV2.eq.level.to[0] === NPV2.eq.chain.input')).toBe(true);
    await dock.end();
    expect(db()).toBeCloseTo(4, 5);
    await dock.end();
    expect(db()).toBeCloseTo(-6, 5);
    // the next song's gain is asked for ahead: it's there when the song starts
    const asked = dock.fetch.mock.calls
      .map(([u]) => String(u))
      .filter((u) => u.includes('loudness'));
    expect(asked[0]).toBe('/api/player/loudness?ids=1,2');
    dock.run('npv2SetNormalize(false)');
    expect(db()).toBeCloseTo(0, 5);
  });

  it('keeps to the profile’s target, and songs of an album in order to each other', async () => {
    server.settings = { loudness_mode: 'smart', loudness_target: -14 };
    server.tracks = { 1: gains(-9, -7), 2: gains(4, -7), 3: gains(-10, -1) };
    const { dock, db } = await playing();
    expect(db()).toBeCloseTo(-3, 5);
    await dock.end();
    expect(db()).toBeCloseTo(-3, 5);
    await dock.end(); // another album's song, on its own
    expect(db()).toBeCloseTo(-6, 5);
  });

  it('levels here even when /player’s levelling is off', async () => {
    server.settings = { loudness_mode: 'off' };
    const { db } = await playing(SONGS.slice(0, 1));
    expect(db()).toBeCloseTo(-9, 5);
  });

  it('crossfade’s second song is at its own level, through the same equalizer', async () => {
    const { dock } = await playing();
    const xa = document.getElementById('audio-player-xfade') as HTMLMediaElement;
    dock.run('npv2LevelFade')(xa, dock.run('npQueue[1]'));
    dock.run('npv2LevelFade')(xa, dock.run('npQueue[1]'));
    const wired = chain.filter((n) => n.source === xa);
    expect(wired).toHaveLength(1); // an element can be wired only once
    const level = wired[0].to[0] as FakeNode;
    expect(20 * Math.log10(level.gain.value)).toBeCloseTo(4, 5);
    expect(level.to).toEqual([dock.run('NPV2.eq.chain.input')]);
    // the song still playing keeps its own
    expect(20 * Math.log10(dock.run('NPV2.eq.level.gain.value'))).toBeCloseTo(-9, 5);
  });

  it('compression is another setting, and levelling doesn’t switch it on', async () => {
    const { dock } = await playing();
    const comp = dock.run('NPV2.eq.comp') as FakeNode;
    expect([comp.threshold.value, comp.ratio.value]).toEqual([0, 1]);
    dock.run('npv2SetCompress(true)');
    expect([comp.threshold.value, comp.ratio.value]).toEqual([-18, 4]);
    dock.run('npv2SetNormalize(false)');
    expect([comp.threshold.value, comp.ratio.value]).toEqual([-18, 4]);
    expect((document.getElementById('np-v2-compress-toggle') as HTMLInputElement).checked).toBe(
      true,
    );
    expect((document.getElementById('np-v2-normalize-toggle') as HTMLInputElement).checked).toBe(
      false,
    );
  });
});
