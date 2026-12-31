import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { formatAudioQualityChip } from '../-lib/audio-quality';
import {
  browserTrackUrl,
  getCachedTrack,
  getCachedTrackBlob,
  prefetchUpcomingTracks,
  setPrefetchCount,
} from './crossfade';
import { goodEnough, perHour, setSongKbps, wantedKbps } from './song-size';

const on = (type?: string) =>
  vi.stubGlobal('navigator', { userAgent: 'x', connection: type ? { type } : undefined });

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.unstubAllGlobals();
  setSongKbps(0);
  setSongKbps(0, true);
  setPrefetchCount(0);
});

describe('the size songs are sent in', () => {
  it('is the file itself until somebody picks another', () => {
    expect(wantedKbps()).toBe(0);
    expect(browserTrackUrl('7')).toMatch(/\/stream\/track\/7\?convert=1$/);
    setSongKbps(256);
    expect(browserTrackUrl('7')).toMatch(/\/stream\/track\/7\?convert=1&kbps=256$/);
  });

  it('is its own on mobile data, where the browser can tell', () => {
    setSongKbps(320);
    setSongKbps(128, true);
    on('cellular');
    expect(wantedKbps()).toBe(128);
    on('wifi');
    expect(wantedKbps()).toBe(320);
    on();
    expect(wantedKbps()).toBe(320);
  });

  it('a better copy than asked for will do, a worse one not', () => {
    expect(goodEnough(0, 128)).toBe(true);
    expect(goodEnough(256, 128)).toBe(true);
    expect(goodEnough(128, 256)).toBe(false);
    expect(goodEnough(320, 0)).toBe(false);
  });

  it('says what an hour of it is', () => {
    expect([320, 256, 128].map(perHour)).toEqual(['about 140 MB', 'about 120 MB', 'about 60 MB']);
  });
});

describe('songs loaded ahead', () => {
  const facts = { format: 'FLAC', bit_depth: 24, sample_rate: 96000, lossless: true };
  const queue = ['now', 's1'].map((id) => ({ type: 'track' as const, id, title: id }));
  const settle = () => new Promise((r) => setTimeout(r, 20));

  function serve() {
    let n = 0;
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: () => `blob:${n++}`,
      revokeObjectURL: vi.fn(),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const kbps = new URLSearchParams(url.split('?')[1]).get('kbps');
        return {
          ok: true,
          headers: new Headers({
            'X-Song-Facts': JSON.stringify(facts),
            ...(kbps ? { 'X-Song-Kbps': kbps } : {}),
          }),
          blob: async () => ({ size: 1000, type: kbps ? 'audio/mp4' : 'audio/flac' }),
        };
      }),
    );
  }

  it('know what they are, and are fetched again when a better size is picked', async () => {
    serve();
    setPrefetchCount(3);
    setSongKbps(128);
    prefetchUpcomingTracks(queue, 0);
    await settle();
    expect(getCachedTrack('s1')).toMatchObject({ kbps: 128, audio: facts });

    setSongKbps(0);
    // the small one isn't what plays now, and isn't joined on to the song before it either
    expect(getCachedTrack('s1')).toBeNull();
    expect(getCachedTrackBlob('s1')).toBeNull();
    prefetchUpcomingTracks(queue, 0);
    await settle();
    expect(getCachedTrack('s1')).toMatchObject({ kbps: 0, audio: facts });
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:0');

    // the whole file is here: a smaller one is no reason to fetch it once more
    setSongKbps(256);
    prefetchUpcomingTracks(queue, 0);
    await settle();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(getCachedTrack('s1')?.kbps).toBe(0);
  });
});

describe('the quality chip', () => {
  const file = { format: 'FLAC', bit_depth: 24, sample_rate: 96000, lossless: true };
  it('says what is heard, and what it was made from', () => {
    const chip = formatAudioQualityChip(file, null, { db: -3.2, basis: 'album' }, 'audio/mp4', 256);
    expect(chip).toMatchObject({
      label: 'AAC 256k · from FLAC 24/96 · -3.2 dB',
      tone: 'standard',
      path: 'Converted',
    });
    expect(formatAudioQualityChip(null, null, null, 'audio/mp4', 128)?.label).toBe('AAC 128k');
    expect(formatAudioQualityChip(file, null, null)?.label).toBe('FLAC 24/96 · Direct');
  });
});
