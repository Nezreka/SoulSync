/**
 * the quality badges with the player's controls: what the server said
 * about the file, nothing it left out, and direct or converted as the
 * browser actually plays it (a 'maybe' file that fell back is converted).
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { PlayerState, QualityBadges, TranscodeInfo } from '../../-engine/engine';

import { QualityBadgeRow, qualityBadges } from './quality-badges';

const FULL: QualityBadges = {
  resolution: '4K',
  hdr: 'Dolby Vision',
  audio: { codec: 'TrueHD', channels: '7.1', atmos: true },
  delivery: 'direct',
};

const texts = (q: QualityBadges | null, t: TranscodeInfo | null = null) =>
  qualityBadges(q, t).map((b) => b.text);

describe('qualityBadges', () => {
  it('reads picture, hdr, atmos, sound, then how it plays', () => {
    expect(texts(FULL)).toEqual(['4K', 'Dolby Vision', 'Atmos', 'TrueHD 7.1', 'Direct']);
  });

  it('shows nothing the server left out', () => {
    expect(texts({ delivery: 'direct' })).toEqual(['Direct']);
    expect(texts({ resolution: '720p', audio: { codec: 'AAC' }, delivery: 'direct' })).toEqual([
      '720p',
      'AAC',
      'Direct',
    ]);
    // an older server with no block, playing as it is: no badges at all
    expect(texts(null)).toEqual([]);
  });

  it('says what a conversion gives', () => {
    const t: TranscodeInfo = { video: 'h264', audio: 'aac', reasons: [], quality: '1080p' };
    expect(texts({ ...FULL, delivery: 'converted', converted_to: '1080p · SDR' }, t).at(-1)).toBe(
      'Converted · 1080p · SDR',
    );
    // the browser fell back to the converter after the answer said direct
    const fell: TranscodeInfo = { video: 'h264', audio: 'aac', reasons: [] };
    expect(texts(FULL, fell).at(-1)).toBe('Converted');
    // an older server: the rung alone
    expect(texts(null, t)).toEqual(['Converted · 1080p']);
  });
});

describe('QualityBadgeRow', () => {
  it('renders the badges, the converted one explaining itself', () => {
    const state = {
      source: { via: 'disk', tookMs: 1, quality: { ...FULL, delivery: 'converted' } },
      transcode: { video: 'h264', audio: 'aac', reasons: ['HEVC video to H.264'], encoder: 'CPU' },
    } as unknown as PlayerState;
    render(<QualityBadgeRow state={state} />);
    const list = screen.getByRole('list', { name: 'Playing quality' });
    expect(list.textContent).toContain('Dolby Vision');
    expect(screen.getByText('Converted').getAttribute('title')).toBe('HEVC video to H.264');
  });

  it('renders nothing without anything to say', () => {
    const state = { source: null, transcode: null } as unknown as PlayerState;
    const { container } = render(<QualityBadgeRow state={state} />);
    expect(container.innerHTML).toBe('');
  });
});
