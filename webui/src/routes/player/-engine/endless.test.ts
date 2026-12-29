/**
 * endless in the browser. the sound is checked by ear, in a way: a small audio
 * clock that mixes what was set on it, and a song whose places are known, so
 * a jump that isn't on the sample, or a fade that dips, shows in the mix
 */

import { describe, expect, it, vi } from 'vitest';

import { type EndlessPlan, EndlessSound, type Jump, pickJump, whereIs } from './endless';

const RATE = 8000;

// ── a clock that mixes ─────────────────────────────────────────────────

type Mark =
  | { t: number; v: number; how: 'set' | 'line' }
  | { t: number; c: Float32Array; d: number };
class Param {
  marks: Mark[] = [];
  private first = 1;
  set value(v: number) {
    this.first = v;
  }
  setValueAtTime(v: number, t: number) {
    this.marks.push({ t, v, how: 'set' });
  }
  linearRampToValueAtTime(v: number, t: number) {
    this.marks.push({ t, v, how: 'line' });
  }
  // near enough: there a little later
  setTargetAtTime(v: number, t: number) {
    this.setValueAtTime(v, t + 0.05);
  }
  setValueCurveAtTime(c: Float32Array, t: number, d: number) {
    this.marks.push({ t, c, d });
  }
  cancelScheduledValues(t: number) {
    this.marks = this.marks.filter((m) => m.t < t);
  }
  at(t: number): number {
    let v = this.first;
    let since = 0;
    for (const m of this.marks) {
      if ('c' in m) {
        if (t < m.t) break;
        const x = Math.min(1, (t - m.t) / m.d) * (m.c.length - 1);
        const k = Math.min(m.c.length - 2, Math.floor(x));
        v = m.c[k] + (m.c[k + 1] - m.c[k]) * (x - k);
      } else if (m.how === 'line') {
        if (t < m.t) return v + ((m.v - v) * Math.max(0, t - since)) / (m.t - since);
        v = m.v;
      } else if (t < m.t) break;
      else v = m.v;
      since = m.t;
    }
    return v;
  }
}
class Node {
  gain = new Param();
  to: Node | null = null;
  connect(n: Node) {
    this.to = n;
    return n;
  }
  disconnect() {
    this.to = null;
  }
}
class Source extends Node {
  buffer: { getChannelData: (c: number) => Float32Array } | null = null;
  onended: (() => void) | null = null;
  when = Infinity;
  offset = 0;
  until = Infinity;
  over = false;
  constructor(private readonly clock: Clock) {
    super();
  }
  start(when: number, offset: number) {
    this.when = when;
    this.offset = offset;
  }
  stop(when = this.clock.currentTime) {
    this.until = Math.max(when, this.clock.currentTime);
  }
}
class Clock {
  currentTime = 0;
  sources: Source[] = [];
  mixed: number[] = [];
  createGain = () => new Node();
  createBufferSource = () => {
    const s = new Source(this);
    this.sources.push(s);
    return s;
  };
  /** go on, a block at a time; what ended says so a little late, as it does */
  run(seconds: number, dry?: { param: Param; song: Float32Array; from: number }) {
    const end = this.currentTime + seconds;
    while (this.currentTime < end - 1e-9) {
      for (let i = 0; i < 80; i++) {
        const t = this.currentTime + i / RATE;
        let v = 0;
        for (const s of this.sources) {
          if (s.over || t < s.when - 1e-9 || t >= s.until || !s.to) continue;
          const data = s.buffer!.getChannelData(0);
          v += (data[Math.round((s.offset + t - s.when) * RATE)] ?? 0) * s.to.gain.at(t);
        }
        if (dry) v += dry.param.at(t) * (dry.song[Math.round((dry.from + t) * RATE)] ?? 0);
        this.mixed.push(v);
      }
      this.currentTime += 80 / RATE;
      for (const s of this.sources)
        if (!s.over && this.currentTime > s.until + 0.02) {
          s.over = true;
          s.onended?.();
        }
    }
  }
}

// ── a song that is the same two seconds over and over ──────────────────

const LOOP = 2;
function song(seconds: number) {
  const one = new Float32Array(LOOP * RATE);
  let x = 7;
  for (let i = 0; i < one.length; i++) {
    x = (x * 1103515245 + 12345) % 2147483648;
    const t = i / RATE;
    one[i] = 0.3 * Math.sin(2 * Math.PI * (200 + 90 * t) * t) + 0.2 * (x / 1073741824 - 1);
  }
  const data = new Float32Array(seconds * RATE);
  for (let i = 0; i < data.length; i++) data[i] = one[i % one.length];
  return {
    data,
    buffer: {
      numberOfChannels: 1,
      sampleRate: RATE,
      length: data.length,
      duration: seconds,
      getChannelData: () => data,
    } as unknown as AudioBuffer,
  };
}
const plan = (jumps: Jump[]): EndlessPlan => ({
  suited: true,
  why: null,
  beat: 0.1,
  last: Math.max(...jumps.filter(([at, to]) => to < at).map(([at]) => at)),
  jumps,
});
function sound(p: EndlessPlan, s: AudioBuffer, hear?: () => Float32Array | null) {
  const clock = new Clock();
  const dry = new Param();
  const landed = vi.fn();
  const out = {
    ctx: clock as unknown as AudioContext,
    into: new Node() as unknown as AudioNode,
    dry: dry as unknown as AudioParam,
    hear,
  };
  return { clock, dry, landed, it: new EndlessSound(out, s, p, landed, () => 0.5) };
}

describe('the sound', () => {
  it('jumps without a gap, a dip or a doubled beat, for as long as it plays', () => {
    const { data, buffer } = song(20);
    // whole loops apart: what comes after a jump is what would have come anyway
    const {
      clock,
      dry,
      landed,
      it: s,
    } = sound(
      plan([
        [7.3, 3.3, 0.012],
        [12.1, 6.1, 0.03],
        [18.4, 2.4, 0.05],
      ]),
      buffer,
    );
    s.volume(1);
    expect(s.begin(1)).toBe(true);
    clock.run(60, { param: dry, song: data, from: 1 });
    expect(landed.mock.calls.length).toBeGreaterThan(5);
    // two copies that agree, at equal power, are a little louder for some milliseconds. never quieter
    let [low, high] = [1, 1];
    for (let i = 0; i < clock.mixed.length; i++) {
      const should = data[(i + RATE) % (LOOP * RATE)];
      if (Math.abs(should) < 0.01) continue;
      low = Math.min(low, clock.mixed[i] / should);
      high = Math.max(high, clock.mixed[i] / should);
    }
    expect(low).toBeGreaterThan(0.98);
    expect(high).toBeLessThan(1.43);
    // and away from the fades it is the song to the sample
    const off = clock.mixed.filter((v, i) => Math.abs(v - data[(i + RATE) % (LOOP * RATE)]) > 1e-3);
    expect(off.length / clock.mixed.length).toBeLessThan(0.02);
    expect(s.heard()).toBeCloseTo(61, 1);
  });

  it("isn't even that between two places with the same wave", () => {
    const { data, buffer } = song(20);
    const { clock, dry, landed, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer);
    s.begin(1);
    clock.run(30, { param: dry, song: data, from: 1 });
    expect(landed.mock.calls.length).toBeGreaterThan(4);
    for (let i = 0; i < clock.mixed.length; i++)
      expect(Math.abs(clock.mixed[i] - data[(i + RATE) % (LOOP * RATE)])).toBeLessThan(1e-3);
  });

  it('says where in the song it is, and tells the element where it landed', () => {
    const { buffer } = song(20);
    const { clock, landed, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer);
    s.begin(5);
    clock.run(2);
    expect(s.at()).toBeCloseTo(7, 3);
    clock.run(1);
    expect(s.at()).toBeCloseTo(4, 3);
    expect(landed).toHaveBeenCalledTimes(1);
    expect(landed.mock.calls[0][0]).toBeGreaterThan(3.3);
    expect(landed.mock.calls[0][0]).toBeLessThan(3.4);
  });

  it("comes in at your volume, and doesn't click when that changes", () => {
    const { buffer } = song(20);
    const { clock, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer);
    const { master } = s as unknown as { master: Node };
    s.volume(0.3);
    s.begin(1);
    expect(master.gain.at(clock.currentTime)).toBe(0.3);
    const glide = vi.spyOn(master.gain, 'setTargetAtTime');
    s.volume(0.8);
    expect(glide).toHaveBeenCalledWith(0.8, 0, 0.01);
  });

  it('says which way it takes next and which it came by', () => {
    const { buffer } = song(20);
    const ways: Jump[] = [[7.3, 3.3, 0.012]];
    const { clock, it: s } = sound(plan(ways), buffer);
    s.begin(5);
    expect(s.now()).toMatchObject({ length: 20, jumps: ways, next: ways[0], last: null });
    clock.run(3);
    const now = s.now();
    expect(now.last).toBe(ways[0]);
    expect(now.at).toBeCloseTo(s.at());
    expect(now.since).toBeLessThan(1);
  });

  it('stays with the element past the last way back', () => {
    const { buffer } = song(20);
    const { clock, dry, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer);
    expect(s.begin(9)).toBe(false);
    clock.run(0.2);
    expect([s.playing, clock.sources.length, dry.at(clock.currentTime)]).toEqual([false, 0, 1]);
  });

  it('gives the sound back at once, or over a fade while it goes on', () => {
    const { data, buffer } = song(20);
    for (const soft of [false, true]) {
      const { clock, dry, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer);
      s.begin(1);
      clock.run(1, { param: dry, song: data, from: 1 });
      expect(dry.at(clock.currentTime)).toBe(0);
      const at = s.end(soft);
      expect(at).toBeCloseTo(2, 3);
      expect(s.playing).toBe(false);
      const then = clock.mixed.length;
      clock.run(1, { param: dry, song: data, from: 1 });
      for (let i = then; i < clock.mixed.length; i++)
        expect(Math.abs(clock.mixed[i] - data[i + RATE])).toBeLessThan(1e-3);
    }
  });

  it('joins the element on what it really plays, whatever its clock says', () => {
    const { data, buffer } = song(20);
    // the element says 1.0 and is 61 ms further on
    const really = 1.061;
    const heard = () => data.slice(Math.round(really * RATE) - 1024, Math.round(really * RATE));
    const { clock, dry, it: s } = sound(plan([[7.3, 3.3, 0.012]]), buffer, heard);
    s.begin(1);
    clock.run(1, { param: dry, song: data, from: really });
    for (let i = 0; i < clock.mixed.length; i++)
      expect(Math.abs(clock.mixed[i] - data[i + Math.round(really * RATE)])).toBeLessThan(1e-3);
  });
});

describe('where it is', () => {
  // no two places of this one are alike
  const { buffer } = song(LOOP);
  const data = buffer.getChannelData(0);
  const piece = (at: number) => data.slice(Math.round(at * RATE) - 1024, Math.round(at * RATE));

  it('finds it to the sample, turned down or not', () => {
    for (const at of [0.7, 0.8123, 0.951])
      expect(
        whereIs(
          piece(at).map((v) => v * 0.1),
          buffer,
          0.85,
        ),
      ).toBeCloseTo(at, 4);
  });

  it("doesn't guess: silence, something else, or too far off", () => {
    expect(whereIs(new Float32Array(1024), buffer, 0.85)).toBeNull();
    expect(whereIs(piece(1.6), buffer, 0.85)).toBeNull();
    expect(
      whereIs(
        new Float32Array(1024).map((_, i) => Math.sin(i * i)),
        buffer,
        0.85,
      ),
    ).toBeNull();
  });
});

describe('the next jump', () => {
  const p = plan([
    [10, 2, 0.01],
    [10, 4, 0.01],
    [14, 6, 0.01],
    [20, 3, 0.01],
    [6, 16, 0.01],
  ]);
  const picks = (from: number, recent: Jump[] = [], n = 400) => {
    const at: Record<string, number> = {};
    for (let i = 0; i < n; i++) {
      const j = pickJump(p, from, recent, () => (i + 0.5) / n);
      const key = j ? `${j[0]}>${j[1]}` : 'none';
      at[key] = (at[key] ?? 0) + 1;
    }
    return at;
  };

  it('lets a piece play a while first, but never misses the last way back', () => {
    // 24 beats of a tenth of a second: nothing before 11.4
    expect(Object.keys(picks(9)).sort()).toEqual(['14>6', '20>3']);
    expect(picks(19)).toEqual({ '20>3': 400 });
    expect(picks(20.5)).toEqual({ none: 400 });
    expect(picks(19.9)).toEqual({ none: 400 });
  });

  it('goes somewhere else than last time', () => {
    const fresh = picks(3);
    const used = picks(3, [p.jumps[2]]);
    expect(used['14>6']).toBeLessThan(fresh['14>6'] / 3);
    expect(Object.keys(fresh).sort()).toEqual(['10>2', '10>4', '14>6', '20>3', '6>16']);
  });

  it('counts the ways out of one place as one', () => {
    const { '10>2': a, '10>4': b, '14>6': c } = picks(7);
    expect((a + b) / c).toBeGreaterThan(1);
    expect((a + b) / c).toBeLessThan(2);
  });
});
