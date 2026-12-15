import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SceneAudio } from './scenes';

import { AmbientAudio, cleanAudioInput } from './audio';
import { arrangements, frequency, readScore, rememberScore } from './scores';

it('remembers music independently in each world', () => {
  const data = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => data.get(k),
    setItem: (k: string, v: string) => data.set(k, v),
  });
  try {
    rememberScore('sea', 'Glass Tide');
    rememberScore('voyage', 'Orbital Dawn');
    expect(['city', 'sea', 'voyage'].map(readScore)).toEqual([
      'Original',
      'Glass Tide',
      'Orbital Dawn',
    ]);
  } finally {
    vi.unstubAllGlobals();
  }
});

const PAD: SceneAudio = {
  wave: 'sine',
  volume: 0.5,
  chords: [
    [220, 330],
    [196, 294],
  ],
};

interface FakeParam {
  value: number;
  ramps: number[];
  linearRampToValueAtTime: (v: number) => void;
  exponentialRampToValueAtTime: (v: number) => void;
  cancelScheduledValues: () => void;
  setValueAtTime: () => void;
}

const param = (value = 0): FakeParam => ({
  value,
  ramps: [],
  exponentialRampToValueAtTime(v: number) {
    this.value = v;
  },
  linearRampToValueAtTime(v: number) {
    this.ramps.push(v);
    this.value = v;
  },
  cancelScheduledValues: () => {},
  setValueAtTime: () => {},
});

class FakeNode {
  disconnect = vi.fn();
  connect = (to: unknown) => to;
}

class FakeGain extends FakeNode {
  gain = param();
}

class FakeOsc extends FakeNode {
  type: string = 'sine';
  frequency = param();
  detune = param();
  start = vi.fn();
  stop = vi.fn();
}

class FakeAudioContext {
  static instances: FakeAudioContext[] = [];
  state: AudioContextState = 'suspended';
  currentTime = 0;
  destination = {};
  closed = false;
  /** a browser only lets a gesture-less context run when this is set */
  allowRun = false;
  gains: FakeGain[] = [];
  oscs: FakeOsc[] = [];

  constructor() {
    FakeAudioContext.instances.push(this);
  }

  resume() {
    if (this.allowRun) this.state = 'running';
    return Promise.resolve();
  }

  close() {
    this.closed = true;
    return Promise.resolve();
  }

  createGain() {
    const g = new FakeGain();
    this.gains.push(g);
    return g;
  }

  createOscillator() {
    const o = new FakeOsc();
    this.oscs.push(o);
    return o;
  }

  createBiquadFilter() {
    return { type: 'lowpass', frequency: param(), Q: param(), connect: (to: unknown) => to };
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeAudioContext.instances = [];
  (window as unknown as { AudioContext: unknown }).AudioContext = FakeAudioContext;
});

afterEach(() => {
  vi.useRealTimers();
  delete (window as unknown as { AudioContext?: unknown }).AudioContext;
});

/** let the context run the way a returning user would: focus wakes it */
async function wake(ctx: FakeAudioContext) {
  ctx.allowRun = true;
  window.dispatchEvent(new Event('focus'));
  await vi.advanceTimersByTimeAsync(1);
}

describe('the ambient pad', () => {
  it('schedules two brief bridge tones only when cockpit audio is enabled', async () => {
    const audio = new AmbientAudio();
    audio.start(PAD, [], true);
    const ctx = FakeAudioContext.instances[0];
    expect(ctx.oscs).toHaveLength(0);
    await wake(ctx);
    expect(ctx.oscs).toHaveLength(6);
    for (const tone of ctx.oscs.slice(4)) {
      expect(tone.stop.mock.calls[0][0] - tone.start.mock.calls[0][0]).toBeCloseTo(0.16);
    }
    audio.stop();
    audio.start(PAD);
    const other = FakeAudioContext.instances[1];
    await wake(other);
    expect(other.oscs).toHaveLength(4);
    audio.stop();
  });
  it.each(['city', 'sea', 'voyage'])(
    'keeps the original and rotates both %s arrangements in one context',
    async (id) => {
      const tracks = arrangements(id, PAD);
      expect(tracks).toHaveLength(3);
      expect(tracks[0].audio).toBe(PAD);
      const audio = new AmbientAudio();
      audio.start(PAD, tracks);
      const ctx = FakeAudioContext.instances[0];
      await wake(ctx);
      for (const track of tracks.slice(1)) {
        expect(track.melody).toHaveLength(track.audio.chords.length);
        const before = ctx.oscs.length;
        await vi.advanceTimersByTimeAsync(144000);
        const latest = ctx.oscs.slice(-8 - 2 * track.melody![0].length);
        expect(ctx.oscs.length).toBeGreaterThan(before);
        expect(latest[0].frequency.value).toBe(track.audio.chords[0][0]);
        expect(latest[8].frequency.value).toBe(frequency(track.melody![0][0]));
      }
      expect(FakeAudioContext.instances).toHaveLength(1);
      audio.stop();
      await vi.advanceTimersByTimeAsync(500);
      expect(ctx.closed).toBe(true);
    },
  );
  it('schedules nothing into a suspended clock, and starts when it runs', async () => {
    const audio = new AmbientAudio();
    audio.start(PAD);
    const ctx = FakeAudioContext.instances[0];
    // resume is retried on the tick, but the browser still says no
    await vi.advanceTimersByTimeAsync(3_000);
    expect(ctx.oscs).toHaveLength(0);
    // the context finally runs (a gesture, a focus change): the pad begins
    await wake(ctx);
    expect(ctx.oscs.length).toBeGreaterThan(0);
    audio.stop();
  });

  it('begins when the context runs, two detuned voices per note', async () => {
    const audio = new AmbientAudio();
    audio.start(PAD);
    const ctx = FakeAudioContext.instances[0];
    await wake(ctx);
    expect(ctx.oscs).toHaveLength(4);
    audio.stop();
  });

  it("lets a replaced chord's nodes go instead of orphaning them", async () => {
    const audio = new AmbientAudio();
    audio.start(PAD);
    const ctx = FakeAudioContext.instances[0];
    await wake(ctx);
    const firstVoiceGain = ctx.gains[1]; // gains[0] is the master
    expect(firstVoiceGain.disconnect).not.toHaveBeenCalled();
    // the chord cycles, the old voice fades, then its gain disconnects
    await vi.advanceTimersByTimeAsync(9_000 + 3_000);
    expect(firstVoiceGain.disconnect).toHaveBeenCalled();
    audio.stop();
  });

  it('fades out on stop instead of cutting, then closes', async () => {
    const audio = new AmbientAudio();
    audio.start(PAD);
    const ctx = FakeAudioContext.instances[0];
    await wake(ctx);
    const master = ctx.gains[0];
    audio.stop();
    expect(master.gain.ramps).toContain(0);
    expect(ctx.closed).toBe(false);
    await vi.advanceTimersByTimeAsync(500);
    expect(ctx.closed).toBe(true);
  });
});

describe('cleanAudioInput', () => {
  it('refuses audio with no playable chords', () => {
    expect(cleanAudioInput(undefined)).toBeNull();
    expect(cleanAudioInput({ wave: 'sine', volume: 0.5, chords: [] })).toBeNull();
    expect(
      cleanAudioInput({ wave: 'sine', volume: 0.5, chords: [[]] } as unknown as SceneAudio),
    ).toBeNull();
  });

  it('filters junk notes and tames a bogus wave and volume', () => {
    const clean = cleanAudioInput({
      wave: 'bogus',
      volume: NaN,
      chords: [[220, NaN], [330]],
    } as unknown as SceneAudio);
    expect(clean).toEqual({ wave: 'sine', volume: 0, chords: [[330]] });
  });
});
