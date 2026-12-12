/**
 * #2482: a Fake Lossless finding says what the check measured (music up to
 * one point, nothing from another up), not a "cutoff" it never measured. Old
 * findings keep their wording.
 */
import { describe, expect, it } from 'vitest';

import { fakeLosslessSpectrum } from './-tools.core';
import { describeFinding } from './-tools.finding-copy';

describe('fake lossless spectrum bar (#2482)', () => {
  it('draws from what the new check measured', () => {
    expect(
      fakeLosslessSpectrum({ music_to_khz: 15.5, silent_from_khz: 19.5, sample_rate: 44100 }),
    ).toMatchObject({ cutoff: 15.5, expectedMin: 19.5 });
  });
  it('still draws an older finding', () => {
    expect(fakeLosslessSpectrum({ detected_cutoff_khz: 15.4, expected_min_khz: 16 })).toMatchObject(
      {
        cutoff: 15.4,
        expectedMin: 16,
      },
    );
  });
});

const finding = (details: Record<string, unknown>) => ({
  finding_type: 'fake_lossless',
  title: 'Possible fake lossless: a.flac',
  description: '',
  details: { format: 'flac', ...details },
});

describe('fake lossless finding copy', () => {
  it('says what the import check measured', () => {
    expect(
      describeFinding(finding({ music_to_khz: 15.5, silent_from_khz: 19.5 }), 'Re-download')
        .problem,
    ).toBe(
      'This FLAC looks like it was made from a lossy file: it has music up to 15.5 kHz and nothing above 19.5 kHz, where an MP3 or AAC encoder cuts off.',
    );
  });

  it('keeps an older finding’s wording', () => {
    expect(describeFinding(finding({ detected_cutoff_khz: 15.4 }), 'Re-download').problem).toBe(
      'This FLAC looks like it was made from a lossy file: its audio stops at 15.4 kHz.',
    );
  });
});
