import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { formatAudioQualityChip } from '../-lib/audio-quality';
import { sharePageLink } from '../-lib/share';
import { EqPanel } from '../-ui/playback/eq-panel';
import {
  applyEqPreset,
  applyEqToChain,
  buildEqChain,
  effectivePreampDb,
  EQ_BANDS,
  EQ_PRESETS,
  getActiveEqProfile,
  resetEqForTests,
  setEqAutoPreamp,
  setEqBand,
  setEqDevice,
  setEqEnabled,
  setEqPreamp,
} from './eq';

describe('Wave 4 EQ, quality chip, and share helpers', () => {
  beforeEach(() => {
    resetEqForTests();
  });

  it('keeps separate EQ profiles per device and prevents clipping via auto-preamp', () => {
    setEqDevice('headphones');
    setEqBand(0, 6);
    setEqPreamp(2); // manual +2 dB, but band 0 boosted +6 dB
    const hp = getActiveEqProfile();
    expect(hp.enabled).toBe(true);
    expect(hp.gains[0]).toBe(6);
    // Auto-preamp MUST clamp effective preamp to -6 dB to prevent digital clipping
    expect(effectivePreampDb(hp)).toBe(-6);

    // Turning off auto-preamp respects manual preamp
    setEqAutoPreamp(false);
    expect(effectivePreampDb(getActiveEqProfile())).toBe(2);

    // Switching to speakers keeps an independent flat profile
    setEqDevice('speakers');
    expect(getActiveEqProfile().enabled).toBe(false);
    expect(getActiveEqProfile().gains[0]).toBe(0);

    // Bundled AutoEQ headphone presets exist and load cleanly
    expect(EQ_PRESETS.some((p) => p.group === 'AutoEQ Headphones')).toBe(true);
    setEqDevice('headphones');
    applyEqPreset('autoeq_hd650');
    expect(getActiveEqProfile().presetId).toBe('autoeq_hd650');
    expect(getActiveEqProfile().gains[0]).toBe(4.8);
  });

  it('round-trips per-device EQ profiles through localStorage and clamps preamp bounds', () => {
    setEqDevice('headphones');
    applyEqPreset('autoeq_sony_xm5');
    setEqPreamp(25); // must clamp to +6 dB
    expect(getActiveEqProfile().preampDb).toBe(6);

    setEqDevice('speakers');
    setEqBand(1, 3.5);
    setEqPreamp(-40); // must clamp to -12 dB
    expect(getActiveEqProfile().preampDb).toBe(-12);

    setEqDevice('car');
    applyEqPreset('bass');

    // Simulate fresh page reload: clear in-memory cache while preserving localStorage
    resetEqForTests(false);
    expect(getActiveEqProfile().presetId).toBe('bass'); // last active device was 'car'

    setEqDevice('headphones');
    expect(getActiveEqProfile().presetId).toBe('autoeq_sony_xm5');
    expect(getActiveEqProfile().preampDb).toBe(6);

    setEqDevice('speakers');
    expect(getActiveEqProfile().gains[1]).toBe(3.5);
    expect(getActiveEqProfile().preampDb).toBe(-12);
  });

  it('includes valid AutoEQ headphone preset names and 10-band curves', () => {
    const autoEq = EQ_PRESETS.filter((p) => p.group === 'AutoEQ Headphones');
    const names = autoEq.map((p) => p.label);
    expect(names).toEqual(
      expect.arrayContaining([
        'AirPods Pro 2',
        'Sony WH-1000XM5',
        'Sennheiser HD 650',
        'Audio-Technica ATH-M50x',
        'Bose QuietComfort 45',
        'Beyerdynamic DT 770 Pro',
      ]),
    );
    expect(new Set(autoEq.map((p) => p.id)).size).toBe(autoEq.length);
    for (const p of autoEq) {
      expect(p.gains).toHaveLength(10);
      for (const g of p.gains) {
        expect(g).toBeGreaterThanOrEqual(-12);
        expect(g).toBeLessThanOrEqual(12);
      }
      expect(p.preampDb).toBeGreaterThanOrEqual(-12);
      expect(p.preampDb).toBeLessThanOrEqual(6);
    }
  });

  it('builds a 10-band Web Audio BiquadFilterNode chain and bypasses when disabled', () => {
    const filters: {
      type: string;
      frequency: { value: number };
      Q: { value: number };
      gain: {
        value: number;
        setValueAtTime: ReturnType<typeof vi.fn>;
        setTargetAtTime: ReturnType<typeof vi.fn>;
      };
      connect: ReturnType<typeof vi.fn>;
    }[] = [];

    const preampGain = {
      value: 1,
      setValueAtTime: vi.fn(),
      setTargetAtTime: vi.fn(),
    };
    const fakeCtx = {
      currentTime: 5,
      state: 'running',
      createGain: () => ({
        gain: preampGain,
        connect: vi.fn((dest: unknown) => dest),
      }),
      createBiquadFilter: () => {
        const f = {
          type: 'peaking',
          frequency: { value: 0 },
          Q: { value: 1 },
          gain: { value: 0, setValueAtTime: vi.fn(), setTargetAtTime: vi.fn() },
          connect: vi.fn((dest: unknown) => dest),
        };
        filters.push(f);
        return f;
      },
    } as unknown as AudioContext;

    const chain = buildEqChain(fakeCtx);
    expect(chain.filters).toHaveLength(EQ_BANDS.length);
    expect(filters[0].type).toBe('lowshelf');
    expect(filters[9].type).toBe('highshelf');
    expect(filters[4].type).toBe('peaking');

    setEqBand(0, 4);
    applyEqToChain(chain, fakeCtx, getActiveEqProfile(), true);
    expect(filters[0].gain.setValueAtTime).toHaveBeenCalledWith(4, 5);
    expect(preampGain.setValueAtTime).toHaveBeenCalledWith(Math.pow(10, -4 / 20), 5);

    setEqEnabled(false);
    applyEqToChain(chain, fakeCtx, getActiveEqProfile(), true);
    expect(filters[0].gain.setValueAtTime).toHaveBeenLastCalledWith(0, 5);
    expect(preampGain.setValueAtTime).toHaveBeenLastCalledWith(1, 5);
  });

  it('formats hi-res, lossless, converted, and lossy quality chips with ReplayGain', () => {
    const hires = formatAudioQualityChip(
      { format: 'FLAC', bit_depth: 24, sample_rate: 96000, lossless: true },
      null,
      { db: -3.2, basis: 'album' },
    );
    expect(hires?.tone).toBe('hires');
    expect(hires?.label).toBe('FLAC 24/96 · Direct · -3.2 dB');

    const cd = formatAudioQualityChip(
      { format: 'FLAC', bit_depth: 16, sample_rate: 44100, lossless: true },
      null,
      null,
    );
    expect(cd?.tone).toBe('lossless');
    expect(cd?.label).toBe('FLAC 16/44.1 · Direct');

    const mp3 = formatAudioQualityChip(
      { format: 'MP3', bitrate_kbps: 320, lossless: false },
      null,
      null,
    );
    expect(mp3?.tone).toBe('standard');
    expect(mp3?.label).toBe('MP3 320k · Direct');
  });

  it('renders EqPanel with 10 band sliders and AutoEQ presets', () => {
    render(<EqPanel onClose={() => undefined} />);
    expect(screen.getByLabelText('32 Hz')).toBeTruthy();
    expect(screen.getByLabelText('16k Hz')).toBeTruthy();
    const select = screen.getByLabelText('EQ preset') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'autoeq_sony_xm5' } });
    expect(getActiveEqProfile().presetId).toBe('autoeq_sony_xm5');
    expect(getActiveEqProfile().enabled).toBe(true);
  });

  it('uses Web Share API when present and falls back to clipboard', async () => {
    const shareMock = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'share', { value: shareMock, configurable: true });
    expect(await sharePageLink({ title: 'Discovery', url: 'https://example.com/album/1' })).toBe(
      'shared',
    );
    expect(shareMock).toHaveBeenCalledTimes(1);

    Object.defineProperty(navigator, 'share', { value: undefined, configurable: true });
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    expect(await sharePageLink({ title: 'Discovery', url: 'https://example.com/album/1' })).toBe(
      'copied',
    );
    expect(writeText).toHaveBeenCalledWith('https://example.com/album/1');
  });
});
