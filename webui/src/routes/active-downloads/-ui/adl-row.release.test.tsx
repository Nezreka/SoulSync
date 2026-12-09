import { describe, expect, it } from 'vitest';

import type { AdlDownload } from '../-adl.types';

import { subLine } from './adl-row';

const base = {
  task_id: 't',
  title: 'Artist - Album (2020) [FLAC]',
  artist: '',
  album: '',
  artwork: '',
  status: 'completed',
  progress: 100,
  error: null,
  verification_status: null,
  batch_id: 'b',
  batch_name: 'Artist - Album (2020) [FLAC]',
  batch_source: 'Search',
  playlist_id: 'p',
  track_index: 0,
  batch_total: 1,
  timestamp: 0,
  priority: 0,
  quality: '',
  is_persistent_history: false,
} as AdlDownload;

describe('a torrent/usenet release picked from search', () => {
  it('says what its import did', () => {
    const line = subLine(
      { ...base, release_summary: 'imported 12 of 12', release_partial: false },
      false,
    );
    expect(line).toEqual({ text: 'imported 12 of 12', tone: undefined });
  });

  it('warns when some songs did not make it, never a plain success', () => {
    const summary = 'imported 9 of 12; 3 not imported: 10 x.flac: Quality filter';
    const line = subLine({ ...base, release_summary: summary, release_partial: true }, false);
    expect(line).toEqual({ text: summary, tone: 'wait' });
  });

  it('leaves every other completed row as it was', () => {
    expect(subLine({ ...base, artist: 'A', album: 'B' }, false)).toEqual({
      text: 'A · B',
      who: true,
    });
  });
});
