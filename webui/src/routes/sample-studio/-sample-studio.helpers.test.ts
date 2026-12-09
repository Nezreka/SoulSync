import { describe, expect, it } from 'vitest';

import {
  barBeatAt,
  barCount,
  barStartTime,
  beatInterval,
  clamp,
  describeRenderParams,
  downsamplePeaks,
  formatKeyBpm,
  formatTime,
  fxFromStashEntry,
  gridDensity,
  PEAK_TIERS,
  peakTierFor,
  peaksForPixels,
  qualityTier,
  showOnsetTicks,
  slicesFromOnsets,
  suggestChopName,
  suggestChops,
  tempoBucket,
  visiblePeakSlice,
} from './-sample-studio.helpers';
import { DEFAULT_FX } from './-sample-studio.types';

describe('formatTime', () => {
  it('formats seconds as m:ss.t', () => {
    expect(formatTime(0)).toBe('0:00.0');
    expect(formatTime(83.456)).toBe('1:23.4');
    expect(formatTime(600)).toBe('10:00.0');
  });
  it('guards non-finite and negative input', () => {
    expect(formatTime(NaN)).toBe('0:00.0');
    expect(formatTime(-5)).toBe('0:00.0');
    expect(formatTime(Infinity)).toBe('0:00.0');
  });
});

describe('beat math', () => {
  it('beatInterval is 60/bpm and null-safe', () => {
    expect(beatInterval(120)).toBeCloseTo(0.5);
    expect(beatInterval(null)).toBeNull();
    expect(beatInterval(0)).toBeNull();
    expect(beatInterval(-4)).toBeNull();
  });
  it('barBeatAt gives 1-based bar/beat', () => {
    // 120 BPM -> 0.5s beats, 2s bars
    expect(barBeatAt(0, 120)).toEqual({ bar: 1, beat: 1, beatIndex: 0 });
    expect(barBeatAt(0.5, 120)).toEqual({ bar: 1, beat: 2, beatIndex: 1 });
    expect(barBeatAt(2.0, 120)).toEqual({ bar: 2, beat: 1, beatIndex: 4 });
    expect(barBeatAt(4.75, 120)).toEqual({ bar: 3, beat: 2, beatIndex: 9 });
  });
  it('barBeatAt is null without a BPM', () => {
    expect(barBeatAt(4, null)).toBeNull();
  });
  it('barStartTime and barCount agree', () => {
    expect(barStartTime(1, 120)).toBe(0);
    expect(barStartTime(3, 120)).toBeCloseTo(4);
    expect(barCount(8, 120)).toBe(4);
    expect(barCount(7.9, 120)).toBe(3);
    expect(barStartTime(2, null)).toBeNull();
  });
});

describe('downsamplePeaks', () => {
  it('reduces bucket count preserving extremes', () => {
    const min = [-0.1, -0.9, -0.2, -0.3];
    const max = [0.2, 0.4, 0.8, 0.1];
    const out = downsamplePeaks(min, max, 2);
    expect(out.min).toEqual([-0.9, -0.3]);
    expect(out.max).toEqual([0.4, 0.8]);
  });
  it('passes through when target >= length', () => {
    const out = downsamplePeaks([-0.5], [0.5], 4);
    expect(out.min).toEqual([-0.5]);
    expect(out.max).toEqual([0.5]);
  });
  it('handles empty input', () => {
    expect(downsamplePeaks([], [], 10)).toEqual({ min: [], max: [] });
  });
});

describe('qualityTier', () => {
  it('classifies by container first', () => {
    expect(qualityTier(900, 'song.flac')).toBe('lossless');
    expect(qualityTier(4500, 'song.flac')).toBe('hires');
    expect(qualityTier(null, 'song.wav')).toBe('lossless');
  });
  it('classifies lossy by bitrate', () => {
    expect(qualityTier(320, 'song.mp3')).toBe('high');
    expect(qualityTier(128, 'song.mp3')).toBe('other');
    expect(qualityTier(null, 'song.mp3')).toBe('other');
  });
  it('returns unknown with no signal', () => {
    expect(qualityTier(null, null)).toBe('unknown');
    expect(qualityTier(null, '')).toBe('unknown');
  });
});

describe('tempoBucket', () => {
  it('buckets BPM ranges', () => {
    expect(tempoBucket(90)).toBe('slow');
    expect(tempoBucket(110)).toBe('mid');
    expect(tempoBucket(130)).toBe('fast');
    expect(tempoBucket(150)).toBe('fastest');
    expect(tempoBucket(null)).toBeNull();
  });
});

describe('clamp', () => {
  it('clamps into range', () => {
    expect(clamp(5, 0, 10)).toBe(5);
    expect(clamp(-1, 0, 10)).toBe(0);
    expect(clamp(99, 0, 10)).toBe(10);
  });
});

describe('visiblePeakSlice', () => {
  const min = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];
  const max = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19];

  it('returns the whole array for a full-track view', () => {
    const s = visiblePeakSlice(min, max, 100, 0, 100);
    expect(s.min).toEqual(min);
    expect(s.max).toEqual(max);
  });

  it('slices to the visible window when zoomed', () => {
    // 10 buckets over 100s → bucket 2..5 covers 20..50s.
    const s = visiblePeakSlice(min, max, 100, 20, 50);
    expect(s.min).toEqual([2, 3, 4]);
    expect(s.max).toEqual([12, 13, 14]);
  });

  it('clamps out-of-range windows', () => {
    const s = visiblePeakSlice(min, max, 100, -50, 500);
    expect(s.min).toEqual(min);
    expect(s.max).toEqual(max);
  });

  it('returns at least one bucket for a degenerate window', () => {
    const s = visiblePeakSlice(min, max, 100, 50, 50);
    expect(s.min.length).toBeGreaterThan(0);
  });
});

describe('slicesFromOnsets', () => {
  it('splits the region at onsets inside it', () => {
    const slices = slicesFromOnsets([0.5, 1.0, 1.5, 5.0], 0, 2);
    expect(slices).toEqual([
      { start: 0, end: 0.5 },
      { start: 0.5, end: 1.0 },
      { start: 1.0, end: 1.5 },
      { start: 1.5, end: 2 },
    ]);
  });

  it('returns the whole region when there are no onsets inside', () => {
    expect(slicesFromOnsets([5.0, 6.0], 0, 2)).toEqual([{ start: 0, end: 2 }]);
  });

  it('ignores onsets on the exact region edges', () => {
    expect(slicesFromOnsets([0, 2], 0, 2)).toEqual([{ start: 0, end: 2 }]);
  });

  it('handles a reversed region', () => {
    expect(slicesFromOnsets([1.0], 2, 0)).toEqual([
      { start: 0, end: 1.0 },
      { start: 1.0, end: 2 },
    ]);
  });

  it('returns nothing for an empty region', () => {
    expect(slicesFromOnsets([1.0], 1, 1)).toEqual([]);
  });
});

describe('suggestChopName', () => {
  it('builds a readable default name from the title and start time', () => {
    expect(suggestChopName('Midnight Groove', 12)).toBe('Midnight Groove · 0:12 chop');
  });

  it('falls back to Untitled for blank titles', () => {
    expect(suggestChopName('  ', 65)).toBe('Untitled · 1:05 chop');
    expect(suggestChopName(null, 0)).toBe('Untitled · 0:00 chop');
  });
});

describe('suggestChops', () => {
  const peaks = {
    min: Array.from({ length: 1500 }, (_, i) => -Math.abs(Math.sin(i / 37)) * 0.8),
    max: Array.from({ length: 1500 }, (_, i) => Math.abs(Math.sin(i / 37)) * 0.8),
  };
  // 120 BPM -> 2s bars; 60s -> 30 bars.
  const onsets = [2.1, 4.2, 10.5, 10.9, 11.3, 30.2, 50.1];

  it('returns bar-grid chops labeled by bar when BPM is known', () => {
    const out = suggestChops({ bpm: 120, durationS: 60, peaks, onsets, count: 4 });
    expect(out.length).toBeLessThanOrEqual(4);
    expect(out.length).toBeGreaterThan(0);
    for (const c of out) {
      expect(c.label).toMatch(/^Bars \d+–\d+$/);
      expect(c.end - c.start).toBeCloseTo(4, 1); // 2 bars @120bpm
      expect(c.end).toBeLessThanOrEqual(60);
    }
  });

  it('picks non-overlapping chops sorted by score', () => {
    const out = suggestChops({ bpm: 120, durationS: 60, peaks, onsets, count: 8 });
    for (let i = 1; i < out.length; i++)
      expect(out[i - 1].score).toBeGreaterThanOrEqual(out[i].score);
    for (let i = 0; i < out.length; i++)
      for (let j = i + 1; j < out.length; j++)
        expect(out[i].end <= out[j].start || out[j].end <= out[i].start).toBe(true);
  });

  it('is deterministic', () => {
    const a = suggestChops({ bpm: 120, durationS: 60, peaks, onsets });
    const b = suggestChops({ bpm: 120, durationS: 60, peaks, onsets });
    expect(a).toEqual(b);
  });

  it('falls back to time windows without a BPM', () => {
    const out = suggestChops({ bpm: null, durationS: 60, peaks, onsets, count: 3 });
    expect(out.length).toBe(3);
    for (const c of out) expect(c.label).toMatch(/^\d+:\d\d\.\d–\d+:\d\d\.\d$/);
  });

  it('returns nothing for empty input', () => {
    expect(suggestChops({ bpm: 120, durationS: 0, peaks, onsets })).toEqual([]);
    expect(suggestChops({ bpm: 120, durationS: -5, peaks, onsets })).toEqual([]);
  });
});

describe('formatKeyBpm', () => {
  it('shows the key and BPM when both are known', () => {
    expect(formatKeyBpm({ name: 'C minor', confidence: 0.87 }, 99.4)).toBe('C minor · 99.4 BPM');
  });

  it('shows "key uncertain" below the confidence floor', () => {
    expect(formatKeyBpm({ name: 'C minor', confidence: 0.3 }, 120)).toBe(
      'key uncertain · 120.0 BPM',
    );
  });

  it('hides a null key and shows only the BPM', () => {
    expect(formatKeyBpm(null, 128)).toBe('128.0 BPM');
  });

  it('returns null when neither is known', () => {
    expect(formatKeyBpm(null, null)).toBeNull();
    expect(formatKeyBpm(undefined, undefined)).toBeNull();
  });
});

describe('describeRenderParams', () => {
  it('describes the default FX (always-on fade)', () => {
    expect(describeRenderParams(DEFAULT_FX)).toEqual(['5 ms fade']);
  });

  it('describes a full recipe', () => {
    expect(
      describeRenderParams({
        ...DEFAULT_FX,
        normalize: true,
        reverse: true,
        fadeMs: 10,
        space: 0.5,
        delay: { time: '1/8', feedback: 0.35, mix: 0.2 },
      }),
    ).toEqual([
      'peak normalize',
      'reversed',
      '10 ms fade',
      '0.5 s space',
      '1/8 delay (fb 35%, mix 20%)',
    ]);
  });
});

describe('fxFromStashEntry', () => {
  it('restores the persisted recipe', () => {
    const entry = {
      normalize: 'peak',
      fade_ms: 10,
      reverse: true,
      space: 0.5,
      delay: { time: '1/8', feedback: 0.35, mix: 0.2 },
    } as never;
    expect(fxFromStashEntry(entry)).toEqual({
      normalize: true,
      fadeMs: 10,
      reverse: true,
      space: 0.5,
      delay: { time: '1/8', feedback: 0.35, mix: 0.2 },
    });
  });

  it('falls back to safe defaults for old or malformed rows', () => {
    expect(fxFromStashEntry({} as never)).toEqual(DEFAULT_FX);
    expect(
      fxFromStashEntry({
        fade_ms: -5,
        space: 'huge',
        delay: { time: '1/3', feedback: 9, mix: 9 },
      } as never),
    ).toEqual(DEFAULT_FX);
  });
});

describe('gridDensity', () => {
  it('keeps a whole track calm: no beat lines, bars thinned to powers of two', () => {
    // 3 min at 80.7 BPM across a ~1370px canvas: ~3.1 px per beat
    const g = gridDensity(3.1);
    expect(g.beats).toBe(false);
    expect(g.barEvery).toBeGreaterThanOrEqual(2);
    expect(g.barEvery & (g.barEvery - 1)).toBe(0);
    expect(3.1 * 4 * g.barEvery).toBeGreaterThanOrEqual(28);
  });

  it('shows every bar, then beats and numbers, as you zoom in', () => {
    expect(gridDensity(8)).toEqual({ beats: false, barEvery: 1, labels: false });
    expect(gridDensity(14)).toEqual({ beats: true, barEvery: 1, labels: true });
  });

  it('is safe on nonsense input', () => {
    expect(gridDensity(0)).toEqual({ beats: false, barEvery: 0, labels: false });
    expect(gridDensity(Number.NaN)).toEqual({ beats: false, barEvery: 0, labels: false });
  });
});

describe('showOnsetTicks', () => {
  it('hides the transient firehose on a full-track view', () => {
    expect(showOnsetTicks(492, 1370)).toBe(false);
  });

  it('shows ticks once they are far enough apart', () => {
    expect(showOnsetTicks(40, 1370)).toBe(true);
    expect(showOnsetTicks(0, 1370)).toBe(false);
  });
});

describe('peaksForPixels (zoomed waveform)', () => {
  // 1500 buckets over 180 s, about 8 a second
  const n = 1500;
  const min = Array.from({ length: n }, (_, i) => -((i % 10) + 1) / 10);
  const max = Array.from({ length: n }, (_, i) => ((i % 10) + 1) / 10);

  it('fills every pixel of a deep zoom (it stopped after the first few dozen)', () => {
    // a 5 s window holds ~42 buckets; the canvas is 1000 px wide
    const out = peaksForPixels(min, max, 180, 60, 65, 1000);
    expect(out.min).toHaveLength(1000);
    expect(out.max).toHaveLength(1000);
    // nothing left blank: every column carries a bucket's peak
    expect(out.max.every((v) => v > 0)).toBe(true);
    expect(out.min.every((v) => v < 0)).toBe(true);
    // a bucket spans several pixels: neighbours repeat
    expect(out.max[0]).toBe(out.max[1]);
  });

  it('merges buckets when the window holds more than the width', () => {
    const out = peaksForPixels(min, max, 180, 0, 180, 300);
    expect(out.max).toHaveLength(300);
    // 5 buckets a column: the loudest of them wins
    expect(Math.max(...out.max)).toBe(1);
  });

  it('shows the right part of the track for the window', () => {
    const ramp = Array.from({ length: 100 }, (_, i) => i / 100);
    const out = peaksForPixels(
      ramp.map((v) => -v),
      ramp,
      100,
      50,
      60,
      10,
    );
    expect(out.max[0]).toBeCloseTo(0.5, 5);
    expect(out.max[9]).toBeCloseTo(0.59, 5);
  });

  it('is empty for nothing to draw, and blank past the end of the track', () => {
    expect(peaksForPixels([], [], 10, 0, 10, 100).max).toEqual([]);
    expect(peaksForPixels(min, max, 180, 0, 180, 0).max).toEqual([]);
    const past = peaksForPixels(min, max, 180, 170, 190, 20);
    expect(past.max.slice(-5).every((v) => v === 0)).toBe(true);
  });
});

describe('peakTierFor', () => {
  it('stays on the base tier until the window needs more detail', () => {
    expect(peakTierFor(180, 180, 1000)).toBe(PEAK_TIERS[0]);
    expect(peakTierFor(180, 100, 1000)).toBe(PEAK_TIERS[1]);
    expect(peakTierFor(180, 10, 1000)).toBe(PEAK_TIERS[2]);
    // deeper than the finest tier: the finest, stretched
    expect(peakTierFor(180, 1, 1000)).toBe(PEAK_TIERS[2]);
  });
  it('falls back to the base tier for an unknown size', () => {
    expect(peakTierFor(0, 10, 1000)).toBe(PEAK_TIERS[0]);
    expect(peakTierFor(180, 0, 1000)).toBe(PEAK_TIERS[0]);
  });
});
