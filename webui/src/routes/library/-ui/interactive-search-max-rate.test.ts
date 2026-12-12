/**
 * #2481: the interactive search preview honours a target's highest sample
 * rate, the same as the server, and "All lossless" never caps DSF.
 */
import { describe, expect, it } from 'vitest';

import { EMPTY_ADD, addTargets } from '@/features/settings/tabs/quality';

import type { SourceSearchResult } from '../-library-v2.api';

import { profileTargetRank } from './interactive-search';

const flac = (sample_rate: number) =>
  ({ quality: 'flac', bit_depth: 24, sample_rate, bitrate: 2000 }) as unknown as SourceSearchResult;

const capped = [{ format: 'flac', bit_depth: 24, max_sample_rate: 48000 }, { format: 'flac' }];

describe('profileTargetRank with a capped target', () => {
  it('a copy above the cap falls to the next target', () => {
    expect(profileTargetRank(flac(48000), capped)).toBe(0);
    expect(profileTargetRank(flac(192000), capped)).toBe(1);
  });
});

describe('addTargets with a highest sample rate', () => {
  it('caps the PCM formats and never DSF', () => {
    const out = addTargets([], { ...EMPTY_ADD, format: 'group:lossless', maxSampleRate: '48000' });
    const byFormat = Object.fromEntries(out.map((t) => [t.format, t.max_sample_rate]));
    expect(byFormat).toEqual({ flac: 48000, alac: 48000, wav: 48000, dsf: undefined });
  });
});
